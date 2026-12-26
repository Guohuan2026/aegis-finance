"""M4 on design v2 (M6 increment 2; D-237, Codex BAN): what the treasury table, the simulated book and the Power BI
export read, and how each is logged once.

All three rest on one run log entry, design v2's one recount (D-230), pinned by its id and its result's hash. Nothing is
judged again: the admitted issuers and their filings come from that entry and from the gate round it repeated, and every
file the recount read must still have the hash it logged. The issuers it counted stay apart from those it admitted.

Each output is logged at most once, under the recount's own lock, and all three from one clean commit. A run that stops
before its log line leaves no entry and can be repeated; once logged, the same command names that entry.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from aegis import runlog, runrecord
from aegis.monitor import rules as mrules
from aegis.portfolio import book
from aegis.universe import recount

DESIGN = "v2"
TABLE, BOOK, EXPORT = COMMANDS = ("treasury table", "portfolio exposures", "export powerbi")
NOT_COMPARED = {"db"}  # M1's database: only the Hershey check reads it, and that check runs again (D-236 changed rates)


@dataclass(frozen=True)
class Admitted:
    position: int
    cik: int
    name: str
    counted: bool  # counted for G4 by the recount, not only admitted
    zips: tuple[Path, ...]  # the three filings its gate round judged
    filings: tuple[dict, ...]  # the ones the monitor read, newest first, as the recount logged them


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def universe(log: Path, given: dict[str, Path] | None = None) -> tuple[dict, list[Admitted]]:
    """The pinned recount and its admitted issuers in rank order, judging nothing again. ValueError unless every file
    the recount read is still the one it logged (`given`: a command's own file for a logged input), the monitor policy
    is the same, the issuers are exactly the ones its gate round admitted, and every filing is the one it judged."""
    entry = book.pinned_watchlist(log, book.RECOUNT_V2)
    result, files = entry["result"], entry["inputs"]
    paths = {name: Path((given or {}).get(name, f["path"])) for name, f in files.items() if name not in NOT_COMPARED}
    changed = [f"{name} ({p})" for name, p in sorted(paths.items()) if _sha256(p) != files[name]["sha256"]]
    if mrules.policy_sha256() != result["policy_sha256"]:
        changed.append("the monitor policy")
    if changed:
        raise ValueError(f"not what the recount read: {'; '.join(changed[:3])}")
    record = json.loads(paths["round"].read_text())
    judged = {int(i["cik"]): i for i in record["issuers"] if i["verdict"] in ("admitted", "cleared")}
    states, read = book.watch_states(result), {}
    for f in result["filings"]:
        read.setdefault(int(f["cik"]), []).append(f)
    counted = {int(c) for c in result["count"]["counted"]}
    if set(judged) != set(states) or not counted <= set(states) <= set(read):
        raise ValueError("the recount's issuers are not the ones its gate round admitted")
    out = []
    for cik, s in states.items():
        zips = judged[cik]["zips"]
        if bad := [z["path"] for z in zips if _sha256(Path(z["path"])) != z["sha256"]]:
            raise ValueError(f"CIK {cik}: {Path(bad[0]).name} is not the filing the gate round judged")
        out.append(Admitted(int(s.position), cik, " ".join(s.name.split()), cik in counted,
                            tuple(Path(z["path"]) for z in zips), tuple(read[cik])))  # fmt: skip
    return entry, sorted(out, key=lambda a: a.position)


def require_filings(issuers: list[Admitted], read: list[dict]) -> None:
    """ValueError unless each issuer was read from exactly the 10-Ks the recount logged, newest first and with the same
    times, and then the rest of the three its gate round judged (Codex BAN2)."""
    for a in issuers:
        mine = [f for f in read if f["cik"] == a.cik]
        if tuple(mine[: len(a.filings)]) != a.filings or sorted(f["zip"] for f in mine) != sorted(
            z.name for z in a.zips
        ):
            raise ValueError(f"CIK {a.cik}: the 10-Ks read are not the ones the recount and its gate round used")


def bound(entry: dict) -> dict:
    """What every design v2 result says about the recount it was built from."""
    return {"design": DESIGN, "watchlist_entry": entry["entry_id"], "watchlist_result_sha256": entry["result_sha256"]}


def logged(log: Path) -> dict[str, dict]:
    """Design v2's logged outputs by command, every line of the log checked first (Codex BAP1). ValueError when one
    output is logged twice, is not an evidence line, was built on another recount, is not a clean run that ended well at
    the recount's date, or came from another commit."""
    pin, found = book.RECOUNT_V2, {}
    for e in runlog.verified(log):
        if e.get("command") in COMMANDS and "result" in e and e["result"].get("design") == DESIGN:
            if e["command"] in found:
                raise ValueError(f"design v2's {e['command']} is logged twice; there may be only one")
            found[e["command"]] = e
    for name, e in found.items():
        r = e["result"]
        if e["event"] != runlog.EVIDENCE:
            raise ValueError(f"design v2's logged {name} is not an evidence line")
        if (r.get("watchlist_entry"), r.get("watchlist_result_sha256")) != (pin.entry_id, pin.result_sha256):
            raise ValueError(f"design v2's logged {name} was not built from the pinned recount")
        if (e["code"]["state"], e["as_of"], r.get("exit")) != ("clean", pin.as_of, 0):
            raise ValueError(f"design v2's logged {name} is not a clean, finished run at {pin.as_of}")
    if len({e["code"]["commit"] for e in found.values()}) > 1:
        raise ValueError("design v2's logged outputs come from different commits")
    return found


@contextlib.contextmanager
def once(log: Path, command: str) -> Iterator[tuple[dict | None, dict]]:
    """Hold the recount's lock while `command` runs and logs. Yields the entry already logged, or None with the clean
    commit to run from, which must be the commit of the outputs logged before it."""
    with recount.only_one(log):
        done = logged(log)
        if command in done:
            yield done[command], {}
            return
        code = runrecord.code_version()
        if code["state"] != "clean":
            raise ValueError(f"design v2 is logged from a clean commit only; the checkout is {code['state']}")
        for name, e in done.items():
            if e["code"]["commit"] != code["commit"]:
                raise ValueError(f"design v2's {name} was logged from commit {e['code']['commit'][:7]}, and this is "
                                 f"{code['commit'][:7]}; all three come from one commit")  # fmt: skip
        yield None, code


def _numbers(result: dict) -> dict:
    """The result with the table's unrounded figures as numbers; a blank one stays a text. A filing may tag one amount
    twice, as 3,019 million and as 3.019 billion, and the text then tells which of the two was read (L159)."""

    def number(text: str) -> str | Decimal:
        try:
            n = Decimal(text)
        except InvalidOperation:
            return text
        return n if n.is_finite() else text

    return result | {"rows": [r | {k: number(r[k]) for k in ("value_unrounded",) if k in r} for r in result["rows"]]}


def require_same(log: Path, command: str, result: dict) -> dict:
    """The result whose files may be written: this one or, once the output is logged, the logged one. This one must then
    be the same: the table's unrounded figures as numbers, everything else as it stands (Codex BAO3, BAR2)."""
    done = logged(log).get(command)
    if done is None:
        return result
    if _numbers(done["result"]) != _numbers({"exit": 0, **runlog.plain(result)}):
        raise ValueError(f"this {command} is not the one logged as {done['entry_id'][:12]}, so no file is written")
    return done["result"]


def write_new(path: Path, text: str) -> None:
    """Write a new file. One with the same text, left by a run that stopped before its log line, is kept; one with any
    other text is refused, so no earlier output is written over."""
    if path.exists():
        if path.read_bytes() != text.encode():
            raise ValueError(f"{path} exists with other content; design v2 writes new files only")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
