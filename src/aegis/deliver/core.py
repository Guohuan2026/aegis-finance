"""The deliverables' generator core (M3 increment 10, slice 10b; D-116, D-119).

A deliverable is a fixed Markdown template whose figures are typed references, never typed numbers (Codex ZZ2 A,
amended). A `Fig` names the command whose logged result holds the figure, the path to it inside that result, its
unit, its period and its scenario. `build` takes, for each command, the latest entry in the run log with a recorded
result for the company and cutoff, made from clean code (`allow_dirty` only for trials, and recorded in the
manifest) and, for an evidence line, with exit code 0; it walks each path, formats the value by its unit and fills
the template. Every placeholder must name a figure and every figure must be used. The manifest records, per figure,
the entry, path, unit, period, scenario, the raw value and the text shown, and `check` repeats the whole lookup from
the log, so a figure that was mislabelled, retyped or taken from a changed entry is caught.

The check is exact (M5 slice 1a; D-178, L132): it renders the template again from the values it reads back and
requires the draft to equal that rendering, Sources included, and every pinned entry must be one `build` could have
quoted: the figure's command, the deliverable's company and the figure's cutoff, made from clean code (unless the
manifest records `allow_dirty`) and, for an evidence line, exit code 0 (`unusable`, shared with `sources`). So a
figure moved to another slot, two values swapped, or an entry from another company, command or cutoff is caught even
when the manifest was edited to match. The figures of one command at one cutoff must all pin the same entry, as
`build` pins them. A pinned entry need not be the latest one: a later run of the same command leaves an approved
deliverable checkable, and `newer` reports it as a note, never a problem (Codex AAF1 C).

Every draft built from M5 slice 1b-ii on opens with a stamp written by code, never by the template (D-180, Codex
AAG1 and AAH): the stamp's version, the UTC date built, the filing basis of its figures, the cutoff and the distinct
cutoffs of its figures. The basis comes from each command's source policy (`BASIS`; a command without one is
refused, never guessed). `check` recomputes every field from the figures, and requires the build date to fall
between the latest entry the draft rests on and today, in UTC: the log bounds the build date, it does not prove it.
Only the three approved M3 drafts (D-122), pinned by their manifests' SHA-256, may lack a stamp; they check in
their own layout, so stripping a newer draft's stamp is caught (Codex AAH3).

The template's own text may hold digits only in references (decision and limitation numbers, sections, form names)
and in the cited contract threshold, never in a figure: `stray_digits` finds any other digit.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from aegis import runlog

UNITS = ("$m", "$m from $", "x", "%", "date", "text", "$ a share", "score", "bp", "year", "pt", "count", "flag",
         "$m change", "x change")  # fmt: skip
ONLY = "*"  # a path step: the one value of a one-entry dict (an implied path keyed by its solved value)
PLACEHOLDER = re.compile(r"\{\{([a-z0-9_]+)\}\}")
REFERENCE = re.compile(  # references, not figures: sections, forms, decision and limitation ids, slices
    r"Section \d+\.\d+|\b\d+-[QK]\b|\b8-K\b|\b[DLHGKM]-?\d+\b|§\d+(?:\.\d+)*|\bslice \d+[a-z]+(?:-[ivx]+)?\b"
    r"|not less than 2\.0 to 1\.0"  # the Section 5.03 threshold, a contract term cited in the template
)
STAMP_VERSION = 1
STAMP_FIELDS = ("version", "built", "basis", "as_of", "source_cutoffs")
BASIS = {"credit": "as_of", "liquidity": "as_of", "value": "as_of",  # Hershey's pipeline: filings by each cutoff
         "treasury leverage": "own-year 10-K as filed",  # M4: each issuer's own 10-K as filed (Codex AAH2)
         "portfolio hold": "simulated, no filing",  # the hold case's amounts rest on no filing (D-183)
         "committee decision": "committee record, no filing",  # a signed pack's logged decision (D-184)
         "treasury table": "own-year 10-K as filed", "monitor watchlist": "own-year 10-K as filed",  # M4 (D-195)
         "portfolio exposures": "simulated, no filing"}  # the simulated book (D-165, D-195)  # fmt: skip
UNIVERSE = frozenset({"treasury table", "monitor watchlist", "portfolio exposures"})  # M4's universe-wide entries
GLOBAL = {  # the only paths of a universe entry that select no issuer: its universe-wide metadata (Codex AAR1)
    "monitor watchlist": (("count", "status"), ("count", "message")),
    "portfolio exposures": (("g4_note",), ("config_sha256",)),
}
RELEASE = "release"  # the watchlist's gate status when too few issuers count (D-164): its exit code is 2
SUM, PART = "$sum", "$part"  # path steps: the sum of a field over the matching items; one part of "a; b"
UNSTAMPED = frozenset(
    {  # the three approved M3 drafts (D-122), by manifest SHA-256: no other draft may lack a stamp
        "38fc718fcd4c611f054e9ed13b90c8c37309cf315ac4ce9041c3c199ee2d7c9e",  # credit memo
        "4c42aa9fb5030aba6d79543c92ff9cf62f73b9da7cf22a007ecb5e0fe844699b",  # valuation report
        "22ce410af28c73f9da6448d5f242e4d4a4b74c81f87a8bc055d6cb0cc2399f96",  # stress demo
    }
)


@dataclass(frozen=True)
class Fig:
    key: str
    command: str  # the logged command, e.g. "credit ltm" or "value bridge"
    path: tuple  # keys and list indexes into the result; a dict picks the one list item whose fields match it
    unit: str
    period: str  # what the figure measures over or at, e.g. "LTM to the test date" or "FY2027-FY2031 forecast"
    scenario: str = "base"
    digits: int = 1
    as_of: str | None = None  # the cutoff of the logged result when it is not the deliverable's own (comps; D-120)
    missing: str = ""  # shown when the logged value is null (no gap, no change), stated in words; "" refuses it


@dataclass(frozen=True)
class Source:
    entry_id: str
    command: str
    code: str
    result_sha256: str
    result: dict


def same_cik(a: object, b: object) -> bool:
    """CIKs compared as numbers: M4's tables write them as text, the book as integers (Codex AAR1)."""
    try:
        return int(str(a)) == int(str(b))
    except ValueError:
        return False


def unusable(head: dict, e: dict, cik: int, as_of: str, allow_dirty: bool = False) -> str:
    """Why a deliverable for this company and cutoff may not quote an entry; empty when it may. `head` is the entry's
    start line (for an evidence entry the line itself) and `e` the line that holds its result. A universe-wide M4
    entry is logged once for every issuer, so it may serve any issuer its rows hold (D-195, Codex AAR1); the
    watchlist's exit code 2 is its gate's release (D-164), the one non-zero exit a deliverable may quote (AAR2)."""
    universe = head["command"] in UNIVERSE
    if universe:
        rows = e.get("result", {}).get("rows")
        if not isinstance(rows, list) or not any(isinstance(r, dict) and same_cik(r.get("cik"), cik) for r in rows):
            return f"holds no rows for CIK {cik}"
    elif head["cik"] != cik:
        return f"is for CIK {head['cik']}, not {cik}"
    if head["as_of"] != as_of:
        return f"has cutoff {head['as_of']}, not {as_of}"
    if head["code"].get("state") != "clean" and not allow_dirty:
        return "was made from code that was not clean"
    if e["event"] == runlog.EVIDENCE and e["result"].get("exit") != 0:
        released = (head["command"] == "monitor watchlist" and e["result"].get("exit") == 2
                    and (e["result"].get("count") or {}).get("status") == RELEASE)  # fmt: skip
        if not released:
            return f"failed its check (exit code {e['result'].get('exit')})"
    return ""


def selects(f: Fig, cik: int) -> str:
    """Why a figure of a universe-wide entry may not appear in this issuer's deliverable; empty when it may: its path
    picks the issuer's own rows by CIK, or it is one of the entry's universe-wide fields (Codex AAR1)."""
    if f.command not in UNIVERSE:
        return ""
    if tuple(f.path) in GLOBAL.get(f.command, ()):
        return ""
    picks = [s.get("where", s) if SUM in s else s for s in f.path if isinstance(s, dict) and PART not in s]
    if not picks or not all("cik" in s for s in picks):
        return f"{f.key}: a {f.command} figure must select its rows by CIK"
    if not all(same_cik(s["cik"], cik) for s in picks):
        return f"{f.key}: selects another issuer's rows, not CIK {cik}'s"
    return ""


def _started(entries: tuple[dict, ...]) -> dict[str, dict]:
    return {e["entry_id"]: e for e in entries if e["event"] == runlog.STARTED}


def sources(log: str | Path, cik: int, as_of: str, allow_dirty: bool = False) -> dict[str, Source]:
    """The latest usable entry per command: a recorded result for this company and cutoff, made from clean code, and
    for an evidence line exit code 0."""
    entries = runlog.read_log(log)
    started = _started(entries)
    out: dict[str, Source] = {}
    for e in entries:
        head = started.get(e.get("entry_id")) if e["event"] == runlog.FINISHED else e
        if head is None or "result" not in e or not runlog.usable_result(e):
            continue
        if unusable(head, e, cik, as_of, allow_dirty):
            continue
        out[head["command"]] = Source(e["entry_id"], head["command"], head["code"]["commit"], e["result_sha256"],
                                      e["result"])  # fmt: skip
    return out


def source_at(entry_id: str, command: str, log: str | Path, cik: int, as_of: str, allow_dirty: bool = False) -> Source:
    """A pinned entry as a source, once a deliverable for this company and cutoff may quote it for this command
    (M5 slice 2a-iii-a; D-184): a final quotes the entries its approved draft pins, never the latest."""
    e = runlog.result_of(entry_id, log)
    head = _started(runlog.read_log(log)).get(e["entry_id"]) if e["event"] == runlog.FINISHED else e
    if head is None:
        raise ValueError(f"entry {entry_id[:12]} has no start line")
    if head["command"] != command:
        raise ValueError(f"entry {entry_id[:12]} is from {head['command']!r}, not {command!r}")
    why = unusable(head, e, cik, as_of, allow_dirty)
    if why:
        raise ValueError(f"entry {entry_id[:12]} {why}")
    return Source(e["entry_id"], command, head["code"]["commit"], e["result_sha256"], e["result"])


def walk(result: object, path: tuple) -> object:
    x = result
    for step in path:
        if step == ONLY:
            if not isinstance(x, dict) or len(x) != 1:
                raise ValueError(f"{ONLY} needs a dict with one entry, not {len(x) if isinstance(x, dict) else x!r}")
            (x,) = x.values()
        elif isinstance(step, dict) and PART in step:
            parts = x.split("; ") if isinstance(x, str) else []
            if not -len(parts) <= step[PART] < len(parts):
                raise ValueError(f"no part {step[PART]} of {x!r}")
            x = parts[step[PART]]
        elif isinstance(step, dict) and SUM in step:
            if not isinstance(x, list):
                raise ValueError(f"{step} sums over a list, not a {type(x).__name__}")
            hits = [v for v in x if isinstance(v, dict) and _match(v, step.get("where", {}))]
            if not hits:
                raise ValueError(f"{step} matches no items")
            x = str(sum(_number(v.get(step[SUM])) for v in hits))
        elif isinstance(step, dict):
            if not isinstance(x, list):
                raise ValueError(f"{step} selects from a list, not a {type(x).__name__}")
            hits = [v for v in x if isinstance(v, dict) and _match(v, step)]
            if len(hits) != 1:
                raise ValueError(f"{step} matches {len(hits)} items, not one")
            x = hits[0]
        elif isinstance(step, int):
            if not isinstance(x, list) or not -len(x) <= step < len(x):
                raise ValueError(f"no item {step}")
            x = x[step]
        else:
            if not isinstance(x, dict) or step not in x:
                raise ValueError(f"no field {step!r}")
            x = x[step]
    return x


def _match(item: dict, where: dict) -> bool:
    return all(same_cik(item.get(k), w) if k == "cik" else item.get(k) == w for k, w in where.items())


def _number(raw: object) -> Decimal:
    if raw is None:
        raise ValueError(f"{raw!r} is not a number")
    try:
        return Decimal(str(raw))
    except InvalidOperation:
        raise ValueError(f"{raw!r} is not a number") from None


def show(raw: object, unit: str, digits: int = 1, missing: str = "") -> str:
    """A raw logged value as text in its unit; a missing value is refused, never shown as zero, unless the figure
    says in words what a null means (`missing`, D-121)."""
    if unit not in UNITS:
        raise ValueError(f"unknown unit {unit!r}")
    if (raw is None or raw == "") and missing:  # M4's tables write an unavailable value as "" (D-195)
        return missing
    if unit == "flag":
        if not isinstance(raw, bool):
            raise ValueError(f"{raw!r} is not a flag")
        return "yes" if raw else "no"
    if unit == "count":
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ValueError(f"{raw!r} is not a count")
        return f"{raw:,}"
    if unit == "year":
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ValueError(f"{raw!r} is not a fiscal year")
        return f"FY{raw}"
    if unit in ("date", "text"):
        if not isinstance(raw, str) or not raw:
            raise ValueError(f"{raw!r} is not a {unit}")
        return raw
    v = _number(raw)
    if unit == "$m from $":
        v = v / Decimal(1_000_000)
        unit = "$m"
    if unit == "$m":
        return f"{v:,.{digits}f}"
    if unit == "x":
        return f"{v:,.{digits}f}x"
    if unit == "%":
        return f"{v * 100:,.{digits}f}%"
    if unit == "$ a share":
        return f"${v:,.2f}"
    if unit == "$m change":
        return f"{v:+,.{digits}f}"
    if unit == "x change":
        return f"{v:+,.{digits}f}x"
    if unit == "pt":
        return f"{v * 100:+,.{digits}f} pt"
    if unit == "bp":
        return f"{v:,.0f} bp"
    return f"{v:.{digits}f}"  # score


@dataclass(frozen=True)
class Built:
    text: str
    manifest: dict


def build(template: str, figs: tuple[Fig, ...], log: str | Path, cik: int, as_of: str,
          allow_dirty: bool = False, built: str | None = None,
          pinned: dict[tuple[str, str], str] | None = None) -> Built:  # fmt: skip
    """A deliverable from the latest usable entry per command and cutoff or, given `pinned`, from exactly the entry
    pinned for each (command, cutoff), every figure's pair pinned (a final; D-184)."""
    keys = [f.key for f in figs]
    if len(set(keys)) != len(keys):
        raise ValueError("a figure key is defined twice")
    by_key = {f.key: f for f in figs}
    named = PLACEHOLDER.findall(template)
    unknown = sorted(set(named) - set(by_key))
    unused = sorted(set(by_key) - set(named))
    if unknown or unused:
        raise ValueError(f"placeholders without a figure: {unknown}; figures never used: {unused}")
    if pinned is None:
        srcs = {d: sources(log, cik, d, allow_dirty) for d in {f.as_of or as_of for f in figs}}
    else:
        srcs = {}
        for (command, at), entry_id in sorted(pinned.items()):
            srcs.setdefault(at, {})[command] = source_at(entry_id, command, log, cik, at, allow_dirty)
    wrong = [w for w in (selects(f, cik) for f in figs) if w]
    if wrong:
        raise ValueError("; ".join(wrong))
    used, values = [], {}
    for f in figs:
        s = srcs.get(f.as_of or as_of, {}).get(f.command)
        if s is None:
            kind = "pinned" if pinned is not None else "usable run log"
            raise ValueError(f"{f.key}: no {kind} entry for {f.command!r} at {f.as_of or as_of}")
        try:
            raw = walk(s.result, f.path)
            text = show(raw, f.unit, f.digits, f.missing)
        except ValueError as exc:
            raise ValueError(f"{f.key}: {exc} (entry {s.entry_id[:12]}, {f.command})") from None
        values[f.key] = text
        used.append({"key": f.key, "entry_id": s.entry_id, "command": f.command, "path": list(f.path),
                     "unit": f.unit, "period": f.period, "scenario": f.scenario, "digits": f.digits,
                     "as_of": f.as_of or as_of, "code": s.code, "result_sha256": s.result_sha256,
                     "raw": raw if isinstance(raw, str) else str(raw), "shown": text})  # fmt: skip
    entries = sorted({(u["command"], u["as_of"], u["entry_id"], u["code"], u["result_sha256"]) for u in used})
    stamp = stamp_of(as_of, [(u["command"], u["as_of"]) for u in used], built or today_utc())
    text = render(template, values, entries, stamp=stamp)
    manifest = {"cik": cik, "as_of": as_of, "template_sha256": hashlib.sha256(template.encode()).hexdigest(),
                "text_sha256": hashlib.sha256(text.encode()).hexdigest(), "log": str(log), "allow_dirty": allow_dirty,
                "entries": [{"command": c, "as_of": d, "entry_id": i, "code": code, "result_sha256": sha}
                            for c, d, i, code, sha in entries],
                "figures": used, "stamp": stamp}  # fmt: skip
    return Built(text, manifest)


def render(template: str, values: dict[str, str], rows: list[tuple[str, str, str, str, str]],
           cutoffs: bool = True, stamp: dict | None = None) -> str:  # fmt: skip
    """The draft: its stamp (from slice 1b-ii), the template with each placeholder replaced by its figure, then the
    Sources section."""
    head = stamp_line(stamp) + "\n\n" if stamp else ""
    body = PLACEHOLDER.sub(lambda m: values[m.group(1)], template).rstrip("\n")
    return head + body + "\n\n" + appendix(rows, cutoffs)


def basis_of(command: str, cutoff: str) -> str:
    """The filing basis of a command's results at a cutoff, from its source policy (Codex AAH2)."""
    rule = BASIS.get(command, BASIS.get(command.split()[0]))
    if rule is None:
        raise ValueError(f"no filing basis is recorded for {command!r} (D-180)")
    return f"as_of:{cutoff}" if rule == "as_of" else rule


def stamp_of(as_of: str, figures: list[tuple[str, str]], built: object) -> dict:
    """The stamp of a draft or a pack whose figures are (command, cutoff) pairs (M5 slice 1b-ii; D-180)."""
    return {"version": STAMP_VERSION, "built": built, "basis": sorted({basis_of(c, d) for c, d in figures}),
            "as_of": as_of, "source_cutoffs": sorted({d for _, d in figures})}  # fmt: skip


def stamp_line(stamp: dict) -> str:
    """The stamp as the first line of a draft or an opinion, written by code, never by a template (Codex AAH1)."""
    return (f"*Stamp v{stamp['version']}: built {stamp['built']} (UTC); filing basis {', '.join(stamp['basis'])}; "
            f"as of {stamp['as_of']}; source cutoffs {', '.join(stamp['source_cutoffs'])}.*")  # fmt: skip


def stamp_problems(stamp: object, want: dict, floor: str, today: str) -> list[str]:
    """A stamp against the one its figures imply (`want`, the build date aside), and its build date between the
    latest entry it rests on (`floor`) and today, both UTC dates (Codex AAH2)."""
    if not isinstance(stamp, dict) or sorted(stamp) != sorted(STAMP_FIELDS):
        return [f"the stamp's fields are not {', '.join(STAMP_FIELDS)}"]
    problems = [f"the stamp's {k} is {stamp[k]!r}, not {v!r}" for k, v in want.items()
                if k != "built" and stamp[k] != v]  # fmt: skip
    try:
        built = date.fromisoformat(stamp["built"]).isoformat()
    except (TypeError, ValueError):
        return [*problems, f"the stamp's build date {stamp['built']!r} is not a date"]
    if built < floor:
        problems.append(f"the stamp says built {built}, before the latest entry it rests on ({floor})")
    if built > today:
        problems.append(f"the stamp says built {built}, after today ({today})")
    return problems


def entry_date(e: dict) -> str:
    """The UTC date a result line was written: `recorded_at` (an evidence line) or `finished_at` (a finished run)."""
    return str(e.get("recorded_at") or e.get("finished_at") or "")[:10]


def latest(manifest: dict, log: str | Path) -> str:
    """The UTC date of the latest run log entry a manifest pins."""
    return max(entry_date(runlog.result_of(x["entry_id"], log)) for x in manifest["entries"])


def manifest_sha256(manifest: dict) -> str:
    """The SHA-256 of a manifest as `aegis deliver` writes it: sorted keys, two-space indent, a final newline."""
    return hashlib.sha256((json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()).hexdigest()


def today_utc() -> str:
    return datetime.now(UTC).date().isoformat()


def appendix(rows: list[tuple[str, str, str, str, str]], cutoffs: bool = True) -> str:
    """The sources section: each logged result the draft quotes. A draft built before figures had their own cutoffs
    (slice 10b, D-119) has no Cutoff column, and `check` renders it in that layout."""
    lines = ["## Sources", "", "Every figure above is read from these run log entries (`outputs/run_log.jsonl`); "
             "`aegis deliver check` repeats the lookup.", ""]  # fmt: skip
    if cutoffs:
        lines += ["| Command | Cutoff | Run log entry | Code | Result SHA-256 |", "|---|---|---|---|---|"]
        lines += [f"| {c} | {d} | {i[:12]} | {code[:7]} | {sha[:12]} |" for c, d, i, code, sha in rows]
    else:
        lines += ["| Command | Run log entry | Code | Result SHA-256 |", "|---|---|---|---|"]
        lines += [f"| {c} | {i[:12]} | {code[:7]} | {sha[:12]} |" for c, _, i, code, sha in rows]
    return "\n".join(lines) + "\n"


def check(manifest: dict, text: str, template: str, figs: tuple[Fig, ...], log: str | Path,
          today: str | None = None) -> list[str]:  # fmt: skip
    """Every way a built deliverable can disagree with its log and template; empty when it agrees."""
    problems = []
    if hashlib.sha256(template.encode()).hexdigest() != manifest.get("template_sha256"):
        problems.append("the template has changed since the draft was built")
    if hashlib.sha256(text.encode()).hexdigest() != manifest.get("text_sha256"):
        problems.append("the draft's text has changed since it was built")
    by_key = {f.key: f for f in figs}
    started = _started(runlog.read_log(log))
    cik, cutoff, dirty = manifest.get("cik"), manifest.get("as_of"), bool(manifest.get("allow_dirty"))
    values: dict[str, str] = {}
    rows: set[tuple[str, str, str, str, str]] = set()
    pins: dict[tuple[str, str], set[str]] = {}
    floor = ""  # the UTC date of the latest entry read back
    for u in manifest.get("figures", []):
        f = by_key.get(u["key"])
        if f is None:
            problems.append(f"{u['key']}: not a figure of this template")
            continue
        if (u["command"], u["path"], u["unit"], u["period"], u["scenario"], u.get("as_of", cutoff)) != (
                f.command, plain_path(f.path), f.unit, f.period, f.scenario, f.as_of or cutoff):  # fmt: skip
            problems.append(f"{u['key']}: its source, path, unit, period or scenario differs from the template")
            continue
        if selects(f, cik):
            problems.append(selects(f, cik))
            continue
        try:
            e = runlog.result_of(u["entry_id"], log)
            raw = walk(e["result"], f.path)
            shown = show(raw, f.unit, f.digits, f.missing)
        except ValueError as exc:
            problems.append(f"{u['key']}: {exc}")
            continue
        head = started.get(e["entry_id"]) if e["event"] == runlog.FINISHED else e
        if head is None:
            why = "has no start line"
        elif head["command"] != f.command:
            why = f"is from {head['command']!r}, not {f.command!r}"
        else:
            why = unusable(head, e, cik, f.as_of or cutoff, dirty)
        if why:
            problems.append(f"{u['key']}: entry {e['entry_id'][:12]} {why}")
            continue
        recorded = {"result_sha256": e["result_sha256"], "code": head["code"]["commit"], "digits": f.digits}
        for name, want in recorded.items():  # Codex BAB2, D-219: older manifests may lack a field, never misstate it
            if name in u and u[name] != want:
                problems.append(f"{u['key']}: the manifest's {name} {u[name]!r} differs from {want!r}")
        if shown != u["shown"] or (raw if isinstance(raw, str) else str(raw)) != u["raw"]:
            problems.append(f"{u['key']}: the log gives {shown}, the draft shows {u['shown']}")
        if u["shown"] not in text:
            problems.append(f"{u['key']}: {u['shown']} is not in the draft")
        values[u["key"]] = shown
        floor = max(floor, entry_date(e))
        rows.add((f.command, f.as_of or cutoff, e["entry_id"], head["code"]["commit"], e["result_sha256"]))
        pins.setdefault((f.command, f.as_of or cutoff), set()).add(e["entry_id"])
    for (command, at), ids in sorted(pins.items()):
        if len(ids) > 1:
            problems.append(f"{command} at {at}: its figures pin {len(ids)} entries, not one")
    stamp, want = manifest.get("stamp"), None
    if stamp is None:
        if manifest_sha256(manifest) not in UNSTAMPED:
            problems.append("the draft has no stamp; only the three approved M3 drafts (D-122) may lack one")
    else:
        try:
            want = stamp_of(cutoff, [(f.command, f.as_of or cutoff) for f in figs],
                            stamp.get("built") if isinstance(stamp, dict) else None)  # fmt: skip
        except ValueError as exc:
            problems.append(f"the stamp cannot be checked: {exc}")
        else:
            problems += stamp_problems(stamp, want, floor, today or today_utc())
    if sorted(u["key"] for u in manifest.get("figures", [])) != sorted(by_key):
        problems.append("the manifest does not list every figure of the template")
    elif len(values) == len(by_key):  # every figure was read back, so the whole draft can be rendered again
        cutoffs = all("as_of" in x for x in manifest.get("entries", []))  # a slice 10b draft names no cutoffs
        fields = ("command", "as_of", "entry_id", "code", "result_sha256") if cutoffs else (
            "command", "entry_id", "code", "result_sha256")  # fmt: skip
        pinned = [{k: v for k, v in zip(("command", "as_of", "entry_id", "code", "result_sha256"), r, strict=True)
                   if k in fields} for r in sorted(rows)]  # fmt: skip
        if manifest.get("entries") != pinned:
            problems.append("the manifest's entries are not the ones its figures pin")
        expected = render(template, values, sorted(rows), cutoffs, want)
        if expected != text:
            problems.append(f"the draft is not its template rendered from the log: {first_difference(expected, text)}")
    return problems


def newer(manifest: dict, log: str | Path) -> list[str]:
    """Notes, not problems: each quoted command whose latest usable entry is newer than the one the draft pins. The
    draft stays as approved and checkable; building it again would quote the newer entry (Codex AAF1 C)."""
    notes, latest = [], {}
    cik, cutoff, dirty = manifest.get("cik"), manifest.get("as_of"), bool(manifest.get("allow_dirty"))
    for x in manifest.get("entries", []):
        at = x.get("as_of", cutoff)
        if at not in latest:
            latest[at] = sources(log, cik, at, dirty)
        s = latest[at].get(x["command"])
        if s is not None and s.entry_id != x["entry_id"]:
            notes.append(
                f"{x['command']} at {at}: newer entry {s.entry_id[:12]}; the draft quotes {x['entry_id'][:12]}"
            )
    return notes


def first_difference(expected: str, found: str) -> str:
    """Where a draft first departs from its template rendered again: the line, the column and the text around it."""
    for n, (want, got) in enumerate(zip(expected.split("\n"), found.split("\n"), strict=False), 1):
        if want != got:
            col = next((i for i, (a, b) in enumerate(zip(want, got, strict=False)) if a != b), min(len(want), len(got)))
            lo, hi = max(0, col - 20), col + 20
            return f"line {n}, column {col + 1}: expected {want[lo:hi]!r}, found {got[lo:hi]!r}"
    return f"the draft has {found.count(chr(10)) + 1} lines, the rendering {expected.count(chr(10)) + 1}"


def plain_path(path: tuple) -> list:
    return json.loads(json.dumps(list(path)))


def stray_digits(template: str) -> list[str]:
    """Digits in the template's own text, outside placeholders and references: each would be a typed figure."""
    bare = REFERENCE.sub(" ", PLACEHOLDER.sub(" ", template))
    return sorted({m.group(0) for m in re.finditer(r"\S*\d\S*", bare)})
