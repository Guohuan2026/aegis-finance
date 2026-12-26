"""The run log and the valuation gate (M3 increment 5, slice 5b; CC9, D-090).

Before any valuation result is shown, `valuation_gate` checks the inputs and writes a "started" entry to the
append-only run log, and only then returns a `Ticket`; the valuation command (increment 6) must hold a ticket, and
`check_ticket` confirms the entry is in the log before a result is shown. The gate refuses:

- an assumption set that is not frozen (slice 5a, `require_frozen`);
- a run that is not a verified publication with validation passed, from an approved non-draft set;
- a run whose record does not hold together: its forecast or assumptions file differs from the hash it signed, or
  its recorded inputs no longer hash to its `input_manifest_sha256`;
- a run made from another assumption set than the frozen one;
- a run whose curated tables or concept map have changed since it was made (a changed input needs a new run, and
  so a new record).

A second valuation of the same company, date and command with different inputs (run, set or valuation settings)
is a revision: it needs a stated reason, recorded in the entry, so results cannot be re-run quietly until they look
better (DATA_SCHEMA R8). Each entry later gets a "finished" line with its outcome. The log lives with the run folders
in `outputs/` (git-ignored); it is append-only: lines are never rewritten.

Since slice 10a (D-116, D-117) a "finished" line of a result that was shown carries the result itself, as plain JSON,
with its SHA-256 (`result`, `result_sha256`), so a deliverable can quote a figure from the log rather than from the
screen. A command that is not gated (credit, liquidity, comps) writes a single "evidence" line instead: its inputs'
SHA-256s, its settings, the code commit and its result with that result's hash. `result_of` reads a result back and
checks its hash.
"""

from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import hashlib
import json
import math
import os
import shutil
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from aegis import runrecord
from aegis.credit import metrics
from aegis.model.assumptions import AssumptionSet
from aegis.model.freeze import LEDGER, require_frozen

LOG = Path("outputs/run_log.jsonl")
PUBLIC = ("data", "public")  # the folder of the published extract, which no command writes to (D-239)
STARTED, FINISHED, EVIDENCE = "started", "finished", "evidence"
OUTCOMES = ("shown", "failed", "abandoned")


@dataclass(frozen=True)
class Ticket:
    entry_id: str
    run_id: str
    input_manifest_sha256: str
    approved_assumption_hash: str
    config_hash: str


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def config_hash(config: dict) -> str:
    """SHA-256 of the valuation settings as canonical JSON."""
    return hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def plain(x: object) -> object:
    """A result as plain JSON: dataclasses as objects of their fields, tuples as lists, dates as ISO text, Decimals
    as exact text; a float that is not finite, or a type it does not know, is refused rather than guessed.
    A dataclass's public properties are recorded beside its fields (D-119)."""
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        out = {f.name: plain(getattr(x, f.name)) for f in dataclasses.fields(x)}
        for name in computed(type(x)):  # the figures a command shows from properties (first gap, tightest window)
            out[name] = plain(getattr(x, name))
        return out
    if isinstance(x, dict):
        if not all(isinstance(k, str) for k in x):
            return [[plain(k), plain(v)] for k, v in x.items()]
        return {k: plain(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [plain(v) for v in x]
    if isinstance(x, datetime | date):
        return x.isoformat()
    if isinstance(x, Decimal):
        return str(x)
    if isinstance(x, Path):
        return str(x)
    if isinstance(x, float):
        if not math.isfinite(x):
            raise ValueError(f"a result holds {x}: only finite numbers can be logged")
        return x
    if x is None or isinstance(x, bool | int | str):
        return x
    if hasattr(x, "item"):  # a numpy scalar
        return plain(x.item())
    raise ValueError(f"a result holds a {type(x).__name__}, which the run log cannot record")


def computed(cls: type) -> tuple[str, ...]:
    """A dataclass's public properties, in name order (slice 10b, D-119): a deliverable quotes them as it quotes
    fields, so the log records them too."""
    return tuple(sorted(n for n in dir(cls) if not n.startswith("_") and isinstance(getattr(cls, n, None), property)))


def result_hash(result: object) -> str:
    """SHA-256 of a plain result as canonical JSON (the same rule as `config_hash`)."""
    return config_hash(result)


@dataclass(frozen=True)
class _Held:
    lines: tuple[dict, ...]
    cut: frozenset[int]  # the very lines in memory, by their identity: the same entry from another log is not meant
    asked: set[str]


_HELD: dict[Path, _Held] = {}


@contextlib.contextmanager
def held(path: str | Path, cut: Iterable[str] = ()) -> Iterator[set[str]]:
    """Read this log once for everything inside the block, such as a check of a thousand figures; the block gets the
    set of entries whose results were asked for. Only for a log that nothing writes to, like the published extract.
    `cut` names the entries of that extract from which a private folder was cut: their ids cannot be worked out again,
    so inside the block those lines alone are held to the hash of their result only. The caller has checked the cuts
    first (`reproduce.public_files`)."""
    path, cut = Path(path), set(cut)
    lines = read_log(path)
    _HELD[path] = _Held(lines, frozenset(id(e) for e in lines if e["entry_id"] in cut), set())
    try:
        yield _HELD[path].asked
    finally:
        del _HELD[path]


def read_log(path: str | Path = LOG) -> tuple[dict, ...]:
    """Every line of the log in order; a missing log is empty. Refuses a line that is not a JSON object."""
    path = Path(path)
    if path in _HELD:
        return _HELD[path].lines
    if not path.exists():
        return ()
    out = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}: line {n} is not JSON ({exc.msg})") from None
        if (not isinstance(entry, dict) or entry.get("event") not in (STARTED, FINISHED, EVIDENCE)
                or not isinstance(entry.get("entry_id", ""), str)):  # fmt: skip
            raise ValueError(f"{path}: line {n} is not a run log entry")
        out.append(entry)
    return tuple(out)


def _append(path: Path, entry: dict) -> None:
    """One more line, all of it or none (Codex BAF4): under a lock, the old bytes and the new line go to a temporary
    file beside the log, which then takes the log's place in one step. The old lines are never changed."""
    line = json.dumps(entry, sort_keys=True, allow_nan=False) + "\n"
    path = path.resolve()  # one lock and one file, also through a symlink (Codex BAF5)
    if PUBLIC in zip(path.parts, path.parts[1:], strict=False):  # anywhere below it
        raise ValueError(f"{path.name} is among the published files: no command may write there")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(f".{path.name}.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = path.read_bytes() if path.exists() else b""
        if before and not before.endswith(b"\n"):
            raise ValueError(f"{path} ends in an unfinished line")
        temporary = path.with_name(f".{path.name}.new")
        with open(temporary, "wb") as fh:
            fh.write(before + line.encode())
            fh.flush()
            os.fsync(fh.fileno())
        if path.exists():
            shutil.copymode(path, temporary)
        os.replace(temporary, path)


def run_problems(folder: Path, record: dict, aset: AssumptionSet, cik: int, cutoff: date, root: Path) -> list[str]:
    """Why this run cannot feed a valuation of this frozen set; empty when it can."""
    problems = metrics._check_run(folder, record, cik, cutoff)
    if record.get("publication") != "verified" or (record.get("validation") or {}).get("status") != "passed":
        problems.append("the run is not a verified publication with validation passed")
    if record.get("status") != "approved" or record.get("draft"):
        problems.append("the run is not from an approved set")
    if record.get("assumption_set_id") != aset.set_id:
        problems.append(f"the run used set {str(record.get('assumption_set_id'))[:12]}, not the frozen set "
                        f"{aset.set_id[:12]}: make a run from the frozen set")  # fmt: skip
    side = (record.get("sidecars") or {}).get("assumptions") or {}
    path = folder / side.get("file", runrecord.ASSUMPTIONS)
    if not path.exists() or _sha256(path) != side.get("sha256"):
        problems.append("the assumptions file does not match the run record's hash")
    inputs = record.get("inputs")
    if not isinstance(inputs, dict) or runrecord.manifest_hash(inputs) != record.get("input_manifest_sha256"):
        problems.append("the recorded inputs do not hash to the run's input_manifest_sha256")
        return problems
    if inputs.get("assumption_set_id") != record.get("assumption_set_id"):
        problems.append("the recorded inputs name another assumption set")
    for name, table in sorted(inputs.get("tables", {}).items()):
        if name == "assumptions" or table.get("sha256") is None:
            continue  # the set is checked by content above; a table the run did not have stays absent
        p = root / table["path"]
        if not p.exists() or _sha256(p) != table["sha256"]:
            problems.append(f"the curated table {table['path']} has changed since the run: make a new run")
    for p in runrecord.CONFIG:
        if inputs.get("config", {}).get(p.name) != _sha256(p):
            problems.append(f"the concept configuration {p.name} has changed since the run: make a new run")
    return problems


def valuation_gate(aset: AssumptionSet, run_folder: str | Path, cik: int, cutoff: date, command: str, config: dict,
                   *, revision_reason: str = "", log: str | Path = LOG, ledger: str | Path = LEDGER,
                   root: str | Path = ".", now: datetime | None = None) -> Ticket:  # fmt: skip
    """Check the inputs, write the "started" entry, then return the ticket; a refusal writes nothing."""
    log, folder = Path(log), Path(run_folder)
    frozen = require_frozen(aset, ledger)
    record = json.loads((folder / "model.run.json").read_text())
    problems = run_problems(folder, record, aset, cik, cutoff, Path(root))
    if problems:
        raise ValueError(f"run {folder.name} cannot feed a valuation: " + "; ".join(problems))
    inputs = (record["run_id"], record["input_manifest_sha256"], aset.set_id, config_hash(config))
    logged = read_log(log)
    earlier = [e for e in logged if e["event"] == STARTED and e["cik"] == cik
               and e["as_of"] == cutoff.isoformat() and e["command"] == command]  # fmt: skip
    revision = bool(earlier) and all(
        (e["run_id"], e["input_manifest_sha256"], e["approved_assumption_hash"], e["config_hash"]) != inputs
        for e in earlier)  # fmt: skip
    if revision and not revision_reason.strip():
        raise ValueError(f"{command} for CIK {cik} at {cutoff} was logged before with other inputs: a revision needs "
                         "a stated reason (--revision-reason)")  # fmt: skip
    if "\n" in revision_reason or "\r" in revision_reason:
        raise ValueError("the revision reason must be one line")
    code = runrecord.code_version()
    started = (now or datetime.now(UTC)).astimezone(UTC).isoformat()
    body = {
        "event": STARTED, "seq": len(logged) + 1, "command": command, "cik": cik, "as_of": cutoff.isoformat(),
        "run_id": inputs[0], "input_manifest_sha256": inputs[1], "approved_assumption_hash": inputs[2],
        "frozen_at": frozen.frozen_at, "config_hash": inputs[3], "config": config,
        "code": {k: code.get(k) for k in ("state", "commit")}, "started_at": started,
        "revision": revision, "revision_reason": revision_reason.strip(),
    }  # fmt: skip
    body["entry_id"] = entry_id_of(body)
    _append(log, body)
    return Ticket(body["entry_id"], *inputs)


def check_ticket(ticket: Ticket, log: str | Path = LOG) -> dict:
    """What a valuation command calls before showing a result: the ticket's entry is in the log, started and not
    finished, with the same inputs."""
    entries = read_log(log)
    started = [e for e in entries if e["event"] == STARTED and e.get("entry_id") == ticket.entry_id]
    if not started:
        raise ValueError(f"no run log entry {ticket.entry_id[:12]}: a valuation result needs the gate's entry first")
    e = started[0]
    if (e["run_id"], e["input_manifest_sha256"], e["approved_assumption_hash"], e["config_hash"]) != (
        ticket.run_id,
        ticket.input_manifest_sha256,
        ticket.approved_assumption_hash,
        ticket.config_hash,
    ):
        raise ValueError(f"run log entry {ticket.entry_id[:12]} records other inputs than the ticket")  # fmt: skip
    if any(x["event"] == FINISHED and x.get("entry_id") == ticket.entry_id for x in entries):
        raise ValueError(f"run log entry {ticket.entry_id[:12]} is already finished: a new valuation needs a new entry")
    return e


def finish(ticket: Ticket, outcome: str, error: str = "", log: str | Path = LOG, now: datetime | None = None,
           result: object = None) -> None:  # fmt: skip
    """Append the entry's "finished" line: shown, failed or abandoned. A shown result is recorded with its hash
    (slice 10a); a failed or abandoned run records none."""
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome must be one of {OUTCOMES}")
    if (result is None) != (outcome != "shown"):
        raise ValueError("a shown result must be recorded, and only a shown one")
    check_ticket(ticket, log)
    line = {"event": FINISHED, "entry_id": ticket.entry_id, "outcome": outcome, "error": error,
            "finished_at": (now or datetime.now(UTC)).astimezone(UTC).isoformat()}  # fmt: skip
    if result is not None:
        line["result"] = plain(result)
        line["result_sha256"] = result_hash(line["result"])
    _append(Path(log), line)


def evidence(command: str, cik: int, cutoff: date, inputs: dict[str, str | Path], config: dict, result: object,
             *, log: str | Path = LOG, now: datetime | None = None,
             started_from: dict | None = None) -> str:  # fmt: skip
    """One "evidence" line for a command that is not gated (slice 10a): each input file's SHA-256 (a file that does
    not exist is refused), the settings, the code commit and the result with its hash. With `started_from`, refused
    when the checkout is no longer the one the run began from. Returns the entry id."""
    hashes = {}
    for name, path in sorted(inputs.items()):
        path = Path(path)
        if not path.is_file():
            raise ValueError(f"evidence input {name} is not a file: {path}")
        hashes[name] = {"path": str(path), "sha256": _sha256(path)}
    code = runrecord.code_version()
    body = {"event": EVIDENCE, "seq": len(read_log(log)) + 1, "command": command, "cik": cik,
            "as_of": cutoff.isoformat(), "inputs": hashes, "config": plain(config),
            "code": {k: code.get(k) for k in ("state", "commit")},
            "recorded_at": (now or datetime.now(UTC)).astimezone(UTC).isoformat(), "result": plain(result)}  # fmt: skip
    body["result_sha256"] = result_hash(body["result"])
    body["entry_id"] = entry_id_of(body)
    if started_from is not None and not code == started_from == runrecord.code_version():  # just before the line
        raise ValueError("the checkout changed during the run")
    _append(Path(log), body)
    return body["entry_id"]


def entry_id_of(line: dict) -> str:
    """The SHA-256 of a started or evidence line without its id: the inputs' hashes, date and commit included."""
    body = {k: v for k, v in line.items() if k != "entry_id"}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def checked(e: dict) -> dict:
    """A line with a result, unless the result no longer matches its hash or an evidence line its id: a changed input
    hash, date or commit is found too (Codex BAO1)."""
    if result_hash(e["result"]) != e.get("result_sha256"):
        raise ValueError(f"run log entry {e['entry_id'][:12]}: the result no longer matches its hash")
    cut = any(id(e) in h.cut for h in _HELD.values())
    if e["event"] == EVIDENCE and not cut and entry_id_of(e) != e["entry_id"]:
        raise ValueError(f"run log entry {e['entry_id'][:12]}: the line no longer matches its id")
    return e


def verified(path: str | Path = LOG) -> tuple[dict, ...]:
    """Every line of the log, all of them checked before any is picked by its command, which an edit could hide (Codex
    BAP1): a result against its hash, a started or evidence line against its id and its place in the log, and a
    finished line against an earlier started one. ValueError names the first line that fails."""
    lines, started = read_log(path), set()
    for n, e in enumerate(lines, 1):
        if "result" in e:
            checked(e)
        if e["event"] == FINISHED:
            good = e.get("entry_id") in started
        else:
            good = e.get("entry_id") == entry_id_of(e) and e.get("seq") == n
        if not good:
            raise ValueError(f"{path}: line {n} is not as it was logged, or a line before it is missing")
        if e["event"] == STARTED:
            started.add(e["entry_id"])
    return lines


def usable_result(e: dict) -> bool:
    """A line whose result may be quoted: an evidence line, or a finished line whose outcome is shown (D-219)."""
    return e.get("event") == EVIDENCE or (e.get("event") == FINISHED and e.get("outcome") == "shown")


def result_of(entry_id: str, log: str | Path = LOG) -> dict:
    """The recorded result of a shown valuation or an evidence entry, by full id or a unique prefix of at least 12
    characters; refused when it is missing, ambiguous, not shown or no longer matches its hash or id."""
    if len(entry_id) < 12:
        raise ValueError("an entry id needs at least 12 characters")
    lines = [e for e in read_log(log) if e.get("entry_id", "").startswith(entry_id) and "result" in e]
    if not lines:
        raise ValueError(f"no recorded result for run log entry {entry_id}")
    if len({e["entry_id"] for e in lines}) > 1 or len(lines) > 1:
        raise ValueError(f"run log entry {entry_id} is ambiguous")
    (e,) = lines
    if not usable_result(e):  # Codex BAB1, D-219: the writer forbids it, the reader checks it too
        raise ValueError(f"run log entry {entry_id}: a result on a line that is neither evidence nor a shown finish")
    if Path(log) in _HELD:
        _HELD[Path(log)].asked.add(e["entry_id"])
    return checked(e)


def evidence_of(entry_id: str, log: str | Path = LOG) -> dict:
    """`result_of` for an entry that must be an evidence line. A finished line is refused: its id is its started line's,
    so nothing on it but the result is covered by a hash (Codex BAP1, L92)."""
    e = result_of(entry_id, log)
    if e["event"] != EVIDENCE:
        raise ValueError(f"run log entry {entry_id[:12]} is not an evidence line")
    return e
