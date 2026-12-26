"""The committee record, its check, its sign-off and its log (M5 slices 1b-i, 1b-ii and 2a-i; D-179, D-180, D-182).

A committee pack is a folder holding `record.json`, each role's opinion as written (`<role>.src.md`, whose figures
are references such as `{{memo.key}}`) and as rendered (`<role>.md`), and, once Guohuan signs it off,
`approval.json`. The opinions are drafted in the session, never by code (D-177): Claude drafts the credit officer,
equity analyst and treasury opinions and Codex, a different model, the validator's. `check` proves that:

- every figure an opinion quotes is a figure of a pinned deliverable, read from that deliverable's manifest (pinned
  by its SHA-256) once the deliverable passes its own exact check, never from the latest run (Codex AAG4); each
  rendered opinion equals its source rendered from them, and the source types no other number;
- every paragraph or list item starts with exactly one label, Fact, Assumption or Judgment (Codex AAG2). A Fact
  cites a decision or a limitation, and an Assumption a frozen assumption set or a decision, each of which must
  exist: a quoted figure alone does not make a statement a fact;
- the record names the four roles once each, with a stance and, for support with conditions, the conditions; the
  validator's author drafted no other opinion; and the dissent names exactly the roles that oppose, withhold, have
  a condition not met, or support a decision to decline (Codex AAG3);
- an approval, kept apart in `approval.json`, is Guohuan's and is for the pack as it is now: the SHA-256 of every
  file's path and hash, the approval left out, so any later edit voids it and no edit of the record restores it.

The labels are checked for form and sources, not for truth: whether a statement labelled a Fact is one stays the
validator's and Guohuan's call (L133).

The record's stamp is the pack's (slice 1b-ii; Codex AAH): its version, the UTC date built, the filing bases, the
cutoff and the cutoffs of every source's figures, each recomputed from the pinned manifests. Every rendered opinion
opens with it, and its build date falls on or after the latest entry or source build the pack rests on and on or
before today, while Guohuan's approval is dated between the build and today, in UTC. A pack is final when it checks
with no problems and the approval holds for it (Codex AAH4); a source may be one of the three approved M3 drafts,
which carry no stamp of their own (D-122).

The outcome follows a rule (slice 2a-i; D-181 and D-182, Codex AAI2 and AAJ1): a decline if the credit officer or
the validator opposes; an approval with four unconditional supports; otherwise an approval with conditions or a
decline. Each reservation has an id: each condition of a support with conditions, and each reservation an opposition
names. Each of the decision's conditions answers at least one of them and together they answer every one; each is
explicit (a text and a pass criterion) and testable (its test quotes a figure of a pinned source or gives an `aegis`
command line the parser accepts). A role that withholds blocks sign-off until its stance is resolved, so silence cannot
produce approval. The record's own text types no figure, as the opinions do not; inside a command line only the
record's CIK and ISO dates are exempt (AAJ2). `approve`, which only Guohuan runs, checks the pack afresh and writes
`approval.json` only for the exact SHA-256 reviewed (AAI4, AAJ3); `log_decision` records a final pack's decision once,
from clean code, as a run log evidence line for the final memo and valuation report to quote (AAI5, AAJ4).
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import json
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from aegis import runlog, runrecord
from aegis.deliver import core
from aegis.model import freeze

ROLES = ("credit_officer", "equity_analyst", "treasury", "validator")
STANCES = ("support", "support_with_conditions", "oppose", "withhold")
OUTCOMES = ("approve", "approve_with_conditions", "decline")
DECIDING = ("credit_officer", "validator")  # either one's opposition forces a decline (D-181, Codex AAI2)
DECISION_COMMAND = "committee decision"
RECORD, APPROVAL, APPROVER = "record.json", "approval.json", "Guohuan"
QUOTE = re.compile(r"\{\{([a-z]+)\.([a-z0-9_]+)\}\}")  # a figure of a pinned deliverable: {{memo.key}}
LABEL = re.compile(r"\*\*(Fact|Assumption|Judgment)\.\*\*")
DECISION = re.compile(r"\bD-(\d{3})\b")
LIMITATION = re.compile(r"\bL(\d{3})\b")
ASSUMPTION_SET = re.compile(r"\bset ([0-9a-f]{12})\b")  # a frozen assumption set, by its hash's first 12
COMMAND = re.compile(r"`aegis [a-z][^`]*`")  # a condition's test may give the command line that tests it
ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


@dataclass(frozen=True)
class Known:
    """The ids an opinion may cite: decisions, limitations and frozen assumption sets (first 12 of the hash)."""

    decisions: frozenset[str]
    limitations: frozenset[str]
    sets: frozenset[str]


class Refused(ValueError):
    """A decision is logged once, only for a final pack and only from clean code."""


@dataclass(frozen=True)
class Result:
    problems: list[str]
    notes: list[str]
    approved: bool
    final: bool
    finals: tuple[str, ...] | None = None  # the finals the pack can produce, once its sources and decision hold


def known(root: Path = Path(".")) -> Known:
    """The decisions, limitations and frozen assumption sets the repository records. In a copy without the decision log
    (it is held until H3 is settled), the decisions are those that the index of the public files lists: the ones the
    reports and packs cite (D-239, Codex BAT2)."""
    log, index = root / "docs/DECISIONS.md", root / "data/public/CHECKSUMS.json"
    if log.is_file() or not index.is_file():
        decisions = re.findall(r"^\| D-(\d{3}) \|", log.read_text(), re.M)
    else:
        decisions = json.loads(index.read_text())["decisions"]
    limitations = re.findall(r"^\| L(\d{3}) \|", (root / "docs/LIMITATIONS.md").read_text(), re.M)
    with (root / freeze.LEDGER).open(newline="") as f:
        sets = {row["set_id"][:12] for row in csv.DictReader(f)}
    return Known(frozenset(decisions), frozenset(limitations), frozenset(sets))


def render(source: str, quotes: dict[str, dict[str, str]]) -> str:
    """An opinion's source with each quoted figure replaced by the text its deliverable shows."""
    return QUOTE.sub(lambda m: quotes[m.group(1)][m.group(2)], source)


def stray(source: str) -> list[str]:
    """Numbers typed in an opinion's own text, outside quotes and references: each would be an untraced figure."""
    bare = core.REFERENCE.sub(" ", ASSUMPTION_SET.sub(" ", QUOTE.sub(" ", source)))
    return sorted({m.group(0) for m in re.finditer(r"\S*\d\S*", bare)})


def statements(text: str) -> list[str]:
    """Each paragraph and each list item of an opinion, headings left out."""
    out: list[str] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        current = None
        for line in block.splitlines():
            if line.startswith("#"):
                current = None
            elif current is None or line.startswith("- "):
                out.append(line.removeprefix("- ").strip())
                current = len(out) - 1
            else:
                out[current] += " " + line.strip()
    return out


def statement_problems(n: int, s: str) -> list[str]:
    """One label at the start; a Fact cites a decision or limitation, an Assumption a frozen set or decision."""
    start = LABEL.match(s)
    if not start:
        return [f"statement {n} does not start with a label (Fact, Assumption or Judgment): {s[:40]!r}"]
    if len(LABEL.findall(s)) > 1:
        return [f"statement {n} mixes {len(LABEL.findall(s))} labels; split it"]
    if start.group(1) == "Fact" and not (DECISION.search(s) or LIMITATION.search(s)):
        alone = " (a quoted figure alone is not a source)" if QUOTE.search(s) else ""
        return [f"statement {n} is a Fact that cites no decision or limitation{alone}"]
    if start.group(1) == "Assumption" and not (ASSUMPTION_SET.search(s) or DECISION.search(s)):
        return [f"statement {n} is an Assumption that cites no frozen assumption set or decision"]
    return []


def unknown_ids(source: str, ids: Known) -> list[str]:
    """Cited ids the repository does not record."""
    return ([f"cites D-{d}, which DECISIONS.md does not record" for d in sorted(set(DECISION.findall(source)))
             if d not in ids.decisions]
            + [f"cites L{x}, which LIMITATIONS.md does not record" for x in sorted(set(LIMITATION.findall(source)))
               if x not in ids.limitations]
            + [f"cites set {s}, which the frozen ledger does not record"
               for s in sorted(set(ASSUMPTION_SET.findall(source))) if s not in ids.sets])  # fmt: skip


def pack_sha256(folder: Path) -> str:
    """The SHA-256 of every file's path and SHA-256, sorted by path, the approval left out (hidden files too)."""
    folder = Path(folder)
    lines = []
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder)
        if p.is_file() and rel.as_posix() != APPROVAL and not any(part.startswith(".") for part in rel.parts):
            lines.append(f"{rel.as_posix()}\t{hashlib.sha256(p.read_bytes()).hexdigest()}\n")
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def check(folder: Path, verify: Callable[[Path], list[str]], ids: Known, root: Path = Path("."),
          log: str | Path | None = None, today: str | None = None) -> Result:  # fmt: skip
    """Check a committee pack. `verify` runs a source deliverable's own exact check and returns its problems; `log`
    (default: each source manifest's own) dates the sources' entries; `today` is the UTC date (default: now)."""
    folder, today = Path(folder), today or core.today_utc()
    record = json.loads((folder / RECORD).read_text())
    problems: list[str] = []
    quotes, figures, floor, complete, manifests = _sources(record, verify, root, log, problems)
    problems += _roles(record)
    problems += _outcome(record, quotes)
    sound = complete and not problems  # every source held and the decision is well formed
    stamp, want = record.get("stamp"), None
    if not isinstance(stamp, dict) or sorted(stamp) != sorted(core.STAMP_FIELDS):
        problems.append(f"the stamp's fields are not {', '.join(core.STAMP_FIELDS)}")
    elif complete:  # a failing source is reported already, and the stamp cannot be derived without it
        try:
            want = core.stamp_of(record["cutoff"], figures, stamp["built"])
        except ValueError as exc:
            problems.append(f"the stamp cannot be checked: {exc}")
        else:
            problems += core.stamp_problems(stamp, want, floor, today)
    for r in record["roles"]:
        if r["role"] in ROLES:
            problems += [f"{r['role']}: {p}" for p in _opinion(folder, r, quotes, ids, want)]
    named = {RECORD, APPROVAL} | {f"{role}{end}" for role in ROLES for end in (".src.md", ".md")}
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder)
        if p.is_file() and rel.as_posix() not in named and not any(x.startswith(".") for x in rel.parts):
            problems.append(f"the pack holds {rel.as_posix()}, which the record does not name")
    finals: list[str] | None = None
    if sound:  # the finals' own pins, run on every path that checks a pack (D-188, Codex AAO1)
        from aegis.deliver import final  # imported here: final imports this module

        clash, finals = final.clashes(record, manifests)
        problems += clash
    notes: list[str] = []
    withholding = _withholding(record)
    final = _approval(folder, problems, notes, stamp, today, withholding) and not problems
    if final:
        notes.append("final: the pack checks, its stamp holds and Guohuan approved it")
    elif problems:
        notes.append("not final: the pack has problems")
    elif withholding:
        notes.append(f"not final: {', '.join(withholding)} withholds; an unresolved withhold blocks sign-off (D-181)")
    else:
        notes.append(f"not final: {APPROVER} has not signed off this pack")
    return Result(problems, notes, final, final, None if finals is None else tuple(finals))


def approve(folder: Path, reviewed: str, verify: Callable[[Path], list[str]], ids: Known, root: Path = Path("."),
            log: str | Path | None = None, today: str | None = None) -> list[str]:  # fmt: skip
    """Guohuan's sign-off (D-181, Codex AAI4): the pack is checked afresh and `approval.json` written only for the
    exact SHA-256 reviewed. Returns the refusals, empty once the approval is written. Only Guohuan runs it."""
    folder, today = Path(folder), today or core.today_utc()
    if (folder / APPROVAL).exists():
        return [f"the pack already has {APPROVAL}; only Guohuan removes one"]
    result = check(folder, verify, ids, root, log, today)
    refusals = [f"the pack has a problem: {p}" for p in result.problems]
    if not re.fullmatch(r"[0-9a-f]{64}", reviewed):
        refusals.append("give the full SHA-256 of the pack reviewed, its sixty-four hex digits")
    withholding = _withholding(json.loads((folder / RECORD).read_text()))
    if withholding:
        refusals.append(f"{', '.join(withholding)} withholds; an unresolved withhold blocks sign-off (D-181)")
    now = pack_sha256(folder)
    if reviewed != now:
        refusals.append(f"the pack is now {now}, not the {reviewed} reviewed")
    if not refusals:
        approval = {"by": APPROVER, "date": today, "pack_sha256": now}
        (folder / APPROVAL).write_text(json.dumps(approval, indent=2) + "\n")
    return refusals


def log_decision(folder: Path, verify: Callable[[Path], list[str]], ids: Known, root: Path = Path("."),
                 log: str | Path | None = None, today: str | None = None,
                 now: datetime | None = None) -> str:  # fmt: skip
    """Record a final pack's decision as a run log evidence line, for the finals to quote (D-181, Codex AAI5); the
    record and the approval are its hashed inputs. Returns the entry id; a pack that is not final, or whose decision is
    logged already, is refused."""
    folder, target = Path(folder), log or runlog.LOG
    result = check(folder, verify, ids, root, log, today)
    if not result.final:
        why = (f"problems: {len(result.problems)}, the first: {result.problems[0]}; `aegis committee check` lists them"
               if result.problems else "; ".join(result.notes))  # fmt: skip
        raise Refused(f"the pack is not final: {why}")
    record = json.loads((folder / RECORD).read_text())
    approval = json.loads((folder / APPROVAL).read_text())
    code = runrecord.code_version()
    if code.get("state") != "clean":
        raise Refused(f"the code is {code.get('state')}, not clean: a decision is logged once, from committed code "
                      "(D-182)")  # fmt: skip
    for e in runlog.read_log(target):
        if e.get("command") == DECISION_COMMAND and e.get("result", {}).get("pack_sha256") == approval["pack_sha256"]:
            raise Refused(f"the decision of pack {approval['pack_sha256'][:12]} is logged already, on "
                          f"{e.get('recorded_at')}")  # fmt: skip
    return runlog.evidence(DECISION_COMMAND, record["cik"], date.fromisoformat(record["cutoff"]),
                           {"record": folder / RECORD, "approval": folder / APPROVAL}, {"folder": str(folder)},
                           decision_of(record, approval), log=target, now=now)  # fmt: skip


def decision_of(record: dict, approval: dict) -> dict:
    """The decision of a signed pack as `log_decision` records it, so a final can match the logged decision to the
    pack (D-184, Codex AAL1)."""
    return {"exit": 0, **decision_body(record), "pack_sha256": approval["pack_sha256"], "approved_by": approval["by"],
            "approved_on": approval["date"], "built": record["stamp"]["built"]}  # fmt: skip


def decision_body(record: dict) -> dict:
    """The decision as the record states it, before any sign-off: what a final quotes (D-184, D-188)."""
    return {"outcome": record["decision"]["outcome"], "text": record["decision"]["text"],
            "conditions": record["decision"].get("conditions", []),
            "stances": {r["role"]: r["stance"] for r in record["roles"]},
            "reservations": [{"id": x["id"], "role": r["role"], "text": x.get("text", "")} for r in record["roles"]
                             for x in _named(r)], "dissent": record["dissent"]}  # fmt: skip


def _sources(record: dict, verify: Callable[[Path], list[str]], root: Path, log: str | Path | None,
             problems: list[str]) -> tuple[dict, list[tuple[str, str]], str, bool, dict[str, dict]]:  # fmt: skip
    """Each pinned deliverable's figures, as its manifest shows them, once its manifest and its check hold; the
    (command, cutoff) of every figure; the latest entry date or source build date; whether every source held; and
    the manifests that held, for the finals' guard."""
    quotes: dict[str, dict[str, str]] = {}
    manifests: dict[str, dict] = {}
    figures: list[tuple[str, str]] = []
    floor, complete = "", True
    for s in record["sources"]:
        name, folder = s["name"], Path(root) / s["folder"]
        complete = False  # until this source holds
        if not re.fullmatch(r"[a-z]+", name) or name in quotes:
            problems.append(f"source {name!r}: a source's name is lower-case letters and used once")
            continue
        raw = (folder / "manifest.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != s["manifest_sha256"]:
            problems.append(f"source {name}: its manifest is not the one the record pins")
            continue
        manifest = json.loads(raw)
        if manifest["cik"] != record["cik"] or manifest["as_of"] != record["cutoff"]:
            problems.append(f"source {name}: is for CIK {manifest['cik']} at {manifest['as_of']}, "
                            f"not CIK {record['cik']} at {record['cutoff']}")  # fmt: skip
            continue
        found = verify(folder)
        if found:
            problems += [f"source {name}: {p}" for p in found]
            continue
        quotes[name] = {f["key"]: f["shown"] for f in manifest["figures"]}
        manifests[name] = manifest
        figures += [(f["command"], f.get("as_of", manifest["as_of"])) for f in manifest["figures"]]
        own = manifest.get("stamp")
        floor = max(floor, core.latest(manifest, Path(root) / (log or manifest["log"])),
                    str(own.get("built", "")) if isinstance(own, dict) else "")  # fmt: skip
        complete = True
    complete = complete and len(quotes) == len(record["sources"])
    return quotes, figures, floor, complete, manifests


def _withholding(record: dict) -> list[str]:
    return sorted(r["role"] for r in record["roles"] if r["stance"] == "withhold")


def _typed(where: str, text: str, quotes: dict) -> list[str]:
    """The record's own text: a figure only as a quote of a pinned source that checks, never typed (D-182, AAJ2)."""
    found = stray(text)
    problems = [f"{where} types {', '.join(found)}; quote each figure from a pinned source"] if found else []
    unknown = sorted({f"{ns}.{k}" for ns, k in QUOTE.findall(text) if k not in quotes.get(ns, {})})
    if unknown:
        problems.append(f"{where} quotes {', '.join(unknown)}, which no pinned source that checks defines")
    return problems


def _command_lines(where: str, test: str, cik: object) -> tuple[str, list[str]]:
    """Each `aegis` command line a test gives must parse by the command line's own parser; inside it only the record's
    CIK (after --cik) and ISO dates are exempt from the typed-figure rule (D-182, Codex AAJ2). Returns the test with the
    exempt parts taken out, and the problems."""
    from aegis import cli  # imported here: the command line imports this module

    problems: list[str] = []

    def residue(m: re.Match) -> str:
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                cli.build_parser().parse_args(shlex.split(m.group(0).strip("`"))[1:])
        except (SystemExit, ValueError):
            problems.append(f"{where} gives {m.group(0)}, which is not an `aegis` command line")
        bare = re.sub(rf"--cik[ =]{cik}(?![0-9])", " ", m.group(0).strip("`"))
        return ISO_DATE.sub(lambda d: " " if _iso(d.group(0)) else d.group(0), bare)

    return COMMAND.sub(residue, test), problems


def _iso(text: str) -> bool:
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _reservations(record: dict, quotes: dict) -> tuple[dict[str, str], list[str]]:
    """Each reservation by its id: each condition of a support with conditions and each reservation an opposition
    names (D-182, Codex AAJ1). Returns the ids, each with its role, and the problems."""
    ids: dict[str, str] = {}
    problems: list[str] = []
    for r in record["roles"]:
        role, stance, named = r["role"], r["stance"], r.get("reservations", [])
        if stance == "oppose" and (
            not isinstance(named, list)
            or not named
            or not all(isinstance(x, dict) and str(x.get("text", "")).strip() for x in named)
        ):
            problems.append(f"{role}: an opposition names its reservations, each with an id and a text")
            named = []
        elif stance != "oppose" and named:
            problems.append(f"{role}: only an opposition names reservations")
            named = []
        items = _named(dict(r, reservations=named))
        for n, x in enumerate(items, 1):
            rid = x.get("id") if isinstance(x, dict) else None
            if not isinstance(rid, str) or not rid.strip():
                problems.append(f"{role}: reservation {n} gives no id")
                continue
            if rid in ids:
                problems.append(f"the reservation id {rid} is used twice")
            ids[rid] = role
            problems += _typed(f"the reservation {rid}", str(x.get("text", "")), quotes)
    return ids, problems


def _named(r: dict) -> list:
    """A role's reservations: the conditions of a support with conditions, or the reservations an opposition names."""
    return list(r["conditions"]) if r["stance"] == "support_with_conditions" else list(r.get("reservations", []))


def _outcome(record: dict, quotes: dict) -> list[str]:
    """The outcome rule, the decision's conditions and the record's own text (D-181 and D-182, AAI2, AAJ1, AAJ2)."""
    stance = {r["role"]: r["stance"] for r in record["roles"]}
    outcome, conditions = record["decision"]["outcome"], record["decision"].get("conditions", [])
    if any(stance.get(r) == "oppose" for r in DECIDING):
        allowed: tuple[str, ...] = ("decline",)
    elif all(stance.get(r) == "support" for r in ROLES):
        allowed = ("approve",)
    else:
        allowed = ("approve_with_conditions", "decline")
    problems = []
    sound = sorted(r["role"] for r in record["roles"]) == sorted(ROLES) and set(stance.values()) <= set(STANCES)
    if sound and outcome in OUTCOMES and outcome not in allowed:  # unsound roles are reported by _roles
        problems.append(f"the outcome {outcome} breaks the rule: these stances allow {' or '.join(allowed)} (D-181)")
    ids, found = _reservations(record, quotes) if sound else ({}, [])
    problems += found + _typed("the decision", str(record["decision"].get("text", "")), quotes)
    for d in record["dissent"]:
        problems += _typed(f"the dissent of {d.get('role')}", str(d.get("reason", "")), quotes)
    if not isinstance(conditions, list) or not all(isinstance(c, dict) for c in conditions):
        return [*problems, "the decision's conditions are not a list of conditions"]
    if outcome != "approve_with_conditions":
        return problems + (["only approve with conditions names conditions"] if conditions else [])
    if not conditions:
        problems.append("approve with conditions names no condition")
    answered: set[str] = set()
    for n, c in enumerate(conditions, 1):
        text, test, passes, answers = (str(c.get("text", "")), str(c.get("test", "")), str(c.get("pass", "")),
                                       c.get("answers"))  # fmt: skip
        if not text.strip():
            problems.append(f"condition {n} gives no text")
        if not isinstance(answers, list) or not answers or not all(isinstance(a, str) for a in answers):
            problems.append(f"condition {n} answers no reservation: name the reservation ids it answers")
            answers = []
        problems += [f"condition {n} answers {a}, which is no reservation" for a in answers if a not in ids]
        answered |= set(answers)
        if not QUOTE.search(test) and not COMMAND.search(test):
            problems.append(f"condition {n} is not testable: its test quotes no figure and gives no `aegis` command")
        if not passes.strip():
            problems.append(f"condition {n} gives no pass criterion")
        bare, wrong = _command_lines(f"condition {n}'s test", test, record.get("cik"))
        problems += (_typed(f"condition {n}", text, quotes) + _typed(f"condition {n}'s pass criterion", passes, quotes)
                     + wrong + _typed(f"condition {n}'s test", bare, quotes))  # fmt: skip
    missing = sorted(set(ids) - answered)
    if missing:
        problems.append(f"no condition answers the reservation {', '.join(missing)}")
    return problems


def _roles(record: dict) -> list[str]:
    """The four roles once each, their stances and conditions, the validator's independence, and the dissent."""
    problems = []
    roles, outcome = record["roles"], record["decision"]["outcome"]
    names = [r["role"] for r in roles]
    if sorted(names) != sorted(ROLES):
        problems.append(f"the record's roles are {', '.join(names) or 'none'}, not {', '.join(ROLES)} once each")
    if outcome not in OUTCOMES:
        problems.append(f"the decision {outcome!r} is not one of {', '.join(OUTCOMES)}")
    if not str(record["decision"].get("text", "")).strip():
        problems.append("the decision gives no text")
    others = {r["author"] for r in roles if r["role"] != "validator"}
    for r in roles:
        if r["stance"] not in STANCES:
            problems.append(f"{r['role']}: the stance {r['stance']!r} is not one of {', '.join(STANCES)}")
        if (r["stance"] == "support_with_conditions") != bool(r["conditions"]):
            problems.append(f"{r['role']}: conditions belong to support with conditions, and it needs at least one")
        if r["role"] == "validator" and r["author"] in others:
            problems.append(f"validator: drafted by {r['author']}, who drafted another opinion; the validator is "
                            "independent (D-177)")  # fmt: skip
    must = sorted({r["role"] for r in roles if r["stance"] in ("oppose", "withhold")
                   or any(not c["met"] for c in r["conditions"])
                   or (outcome == "decline" and r["stance"].startswith("support"))})  # fmt: skip
    named = sorted(d["role"] for d in record["dissent"])
    if named != must:
        problems.append(f"the dissent names {', '.join(named) or 'no role'}, but the stances make "
                        f"{', '.join(must) or 'no role'} dissent")  # fmt: skip
    problems += [f"the dissent of {d['role']} gives no reason" for d in record["dissent"]
                 if not str(d.get("reason", "")).strip()]  # fmt: skip
    return problems


def _opinion(folder: Path, r: dict, quotes: dict, ids: Known, want: dict | None) -> list[str]:
    """One role's opinion: its quotes, its exact rendering under the pack's stamp (`want`, None while a source
    fails), the record's hash of it, its numbers and its labels."""
    try:
        source = (folder / f"{r['role']}.src.md").read_text()
        text = (folder / f"{r['role']}.md").read_text()
    except OSError as exc:
        return [f"no opinion: {exc}"]
    problems = []
    missing = sorted({f"{ns}.{k}" for ns, k in QUOTE.findall(source) if k not in quotes.get(ns, {})})
    if missing:
        problems.append(f"quotes {', '.join(missing)}, which no pinned source that checks defines")
    elif want is not None:
        expected = core.stamp_line(want) + "\n\n" + render(source, quotes)
        if text != expected:
            problems.append("the opinion is not its source rendered from the pinned sources: "
                            + core.first_difference(expected, text))  # fmt: skip
    if hashlib.sha256(text.encode()).hexdigest() != r["sha256"]:
        problems.append(f"{r['role']}.md is not the file the record pins")
    if core.PLACEHOLDER.search(source):
        problems.append("a reference without its deliverable's name; write {{memo.key}}")
    typed = stray(source)
    if typed:
        problems.append(f"types numbers outside quotes and references: {', '.join(typed)}")
    found = statements(source)
    if not found:
        problems.append("the opinion states nothing")
    for n, s in enumerate(found, 1):
        problems += statement_problems(n, s)
    return problems + unknown_ids(source, ids)


def _approval(folder: Path, problems: list[str], notes: list[str], stamp: object, today: str,
              withholding: list[str]) -> bool:  # fmt: skip
    """Guohuan's sign-off, valid only for the pack whose hash it records, dated between its build and today, and
    while no role withholds."""
    path = folder / APPROVAL
    if not path.exists():
        return False
    approval = json.loads(path.read_text())
    now = pack_sha256(folder)
    if approval.get("by") != APPROVER:
        problems.append(f"the approval is by {approval.get('by')!r}; only {APPROVER} signs off a pack (D-177)")
        return False
    if approval.get("pack_sha256") != now:
        problems.append(f"the approval is for pack {str(approval.get('pack_sha256'))[:12]}, but the pack is now "
                        f"{now[:12]}: the approval is void")  # fmt: skip
        return False
    when = date.fromisoformat(approval["date"]).isoformat()
    built = str(stamp.get("built", "")) if isinstance(stamp, dict) else ""
    if when < built or when > today:
        problems.append(f"the approval is dated {when}, outside the pack's build date ({built}) to today ({today})")
        return False
    if withholding:
        problems.append(f"the approval is void: {', '.join(withholding)} withholds, and an unresolved withhold "
                        "blocks sign-off (D-181)")  # fmt: skip
        return False
    notes.append(f"approved by {APPROVER} on {when} (pack {now[:12]})" + ("; not valid while the pack has problems"
                                                                          if problems else ""))  # fmt: skip
    return True
