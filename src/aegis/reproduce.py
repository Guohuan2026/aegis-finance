"""Rebuild Hershey's case from the public files and compare it with the approved results (M6 increment 3, D-239).

`aegis reproduce` needs no key, no network and nothing that git does not hold. `data/public/hsy/` has the four public
input files with their manifest; `data/public/run_log_extract.jsonl` has the approved results, as the very lines of the
run log; `data/public/forecasts/` has the six approved forecasts; `data/public/CHECKSUMS.json` says what must come
out. The real commands run one after the other in a new
folder, with a database, run folders and a run log of their own. The project's outputs are never read or written.

A result is compared by its canonical checksum: the SHA-256 of the result as sorted JSON, after `canonical` has
- cut each run id to its content part, and in the one field that names a run's folder kept only the run, because a new
  run has a new time and place;
- written each measured number with ten significant digits, because another machine's C library may differ in the last
  ones, and, in the few places of `AMOUNTS` only, an amount below a tenth of a cent as zero;
- left out two figures the approved lines are too old to hold (`derived`), each of them checked first.
The list of what must come out is part of the code: its own hash is in `PINS`, and it must name the whole case.
Everything else must be the same: texts, dates, whole numbers, flags, missing values and exact decimals.
A checksum that differs is a failure, and the first differing fields are named with both values.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import json
import platform
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from aegis import runlog, runrecord
from aegis.credit.leases import FINANCE_CHECKS

PUBLIC = Path("data/public")
CASE, EXTRACT, INDEX = PUBLIC / "hsy", PUBLIC / "run_log_extract.jsonl", PUBLIC / "CHECKSUMS.json"
FORECASTS = PUBLIC / "forecasts"  # the six approved forecasts, byte for byte as the approved runs wrote them (D-240)
MANIFEST = CASE / "MANIFEST.json"
FACTS, SUBMISSIONS = "companyfacts_HSY_CIK0000047111.json", "submissions_HSY_10K_10Q.json"
H15, HQM = "FRB_h15_extract.zip", "hqm_24_28.xls"
PINS = {
    MANIFEST: "955d2734a67871ca18c0b61305f97f743f3debd343c473854b35655c87e21f02",
    INDEX: "b700a5f8a2a0064aa614493f3bfbd5a836d33653e2675d118814531c1226c930",
}  # what must come out changes only together with the code (Codex BAU3)
CIK, AS_OF, YEAR = 47111, "2026-11-28", 2025
BASE = "hsy_base"
STRESSES = ("hsy_downside", "hsy_stress_revenue", "hsy_stress_margin", "hsy_stress_rates", "hsy_stress_inventory")
REPORTS = ("docs/deliverables/*/*/*/manifest.json", "docs/committee/*/*/record.json")

CUT = "[temporary folder]/"  # stands in an approved line where a private folder was cut from a path
DIGITS = 10
NOISE = 1e-9  # in $ millions: a tenth of a cent
AMOUNTS = {"liquidity quarterly": ("compare.years[]", "schedule.checkpoints[]", "schedule.run.forecast[]")}
_TIME = r"\d{8}T\d{6}\.\d{6}Z-"
FOLDER = ("liquidity quarterly", "schedule.run.folder")  # the one field that names the folder of its run
RUN_ID = re.compile(rf"\b{_TIME}([0-9a-f]{{12}})\b")


def number(x: float, amount: bool = False) -> float:
    """A measured number with ten significant digits; for a dollar amount in $ millions, rounding noise as zero."""
    return 0.0 if x == 0 or (amount and abs(x) < NOISE) else float(f"{x:.{DIGITS}g}")


def derived(command: str, result: dict, approved: bool) -> dict:
    """The result without the two figures that the approved lines are too old to hold: the log has recorded a
    dataclass's properties only since D-119. An approved line must be without them. A new result must have them, and
    each must be what the fields beside it say (Codex BAT4, BAU3)."""
    absent = object()

    def take(row: dict, name: str, value: object) -> None:
        got = row.pop(name, absent)
        if got is not absent if approved else type(got) is not type(value) or got != value:
            raise ValueError(f"{command}: {name} is {'there' if approved else 'not what the fields beside it say'}")

    if command.startswith("value grid"):
        grid = dict(result["grid"])
        if any(c["value"] is None for row in grid["cells"] for c in row):
            raise ValueError(f"{command}: the grid refused a cell")
        take(grid, "refused", [])
        return result | {"grid": grid}
    if command == "credit metrics":
        leases = [dict(lease) for lease in result["leases"]]
        for lease in leases:
            passed = [c["status"] == "pass" for c in lease["checks"] if c["name"] in FINANCE_CHECKS]
            take(lease, "finance_in_debt", all(passed))
        return result | {"leases": leases}
    return result


def canonical(command: str, result: dict, approved: bool = False) -> dict:
    """The form in which two runs of one command are compared (see the module's text)."""
    amounts = AMOUNTS.get(command, ())

    def walk(x: object, path: str) -> object:
        if isinstance(x, dict):
            return {k: walk(v, f"{path}.{k}" if path else k) for k, v in x.items()}
        if isinstance(x, list):
            return [walk(v, f"{path}[]") for v in x]
        if isinstance(x, float):
            return number(x, path.startswith(amounts) if amounts else False)
        if isinstance(x, str):
            return RUN_ID.sub(r"run \1", x.rpartition("/")[2] if (command, path) == FOLDER else x)
        return x

    return walk(derived(command, result, approved), "")


def checksum(command: str, result: dict, approved: bool = False) -> str:
    return runlog.result_hash(canonical(command, result, approved))


def forecast_values(path: Path) -> list[list]:
    """A run's forecast file, every value in $ millions with ten significant digits."""
    with path.open(newline="") as fh:
        return [[r["group"], r["line"], r["fiscal_year"], number(float(r["value"]), True)] for r in csv.DictReader(fh)]


def forecast_checksum(path: Path) -> str:
    return runlog.result_hash(forecast_values(path))


def differences(old: object, new: object, path: str = "") -> Iterator[tuple[str, object, object]]:
    """Each field in which two canonical results differ: its place, the approved value and the rebuilt one."""
    if isinstance(old, dict) and isinstance(new, dict):
        for k in sorted(old.keys() | new.keys()):
            here = f"{path}.{k}" if path else k
            if k in old and k in new:
                yield from differences(old[k], new[k], here)
            else:
                yield here, old.get(k, "(not there)"), new.get(k, "(not there)")
    elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for i, (a, b) in enumerate(zip(old, new, strict=True)):
            yield from differences(a, b, f"{path}[{i}]")
    elif isinstance(old, list) and isinstance(new, list):
        yield f"{path}[]", f"{len(old)} items", f"{len(new)} items"
    elif type(old) is not type(new) or old != new:
        yield path, old, new


def unlike(name: str, old: object, new: object) -> str:
    """One line on two canonical results that differ: how many fields, and the first three with both values."""
    pairs = list(differences(old, new))
    first = "; ".join(f"{p}: {a!r} approved, {b!r} rebuilt" for p, a, b in pairs[:3])
    return f"{name}: {len(pairs)} fields differ: {first}"


def results(log: Path) -> dict[str, dict]:
    """Each command's one result in a run log; a gated command's is on its finished line."""
    started, out = {}, {}
    for e in runlog.read_log(log):
        if e["event"] == runlog.STARTED:
            started[e["entry_id"]] = e["command"]
        elif runlog.usable_result(e):
            command = e.get("command") or started[e["entry_id"]]
            if command in out:
                raise ValueError(f"{log}: {command} is there twice")
            out[command] = runlog.checked(e)["result"]
    return out


def commands(out: Path) -> list[tuple[str, int, list[str]]]:
    """The case, in order: a name for each step, the exit code it must have, and the command line. The five stress sets
    miss the approved benchmark on amounts, as when they were approved, and so exit with 2 (D-006, L68)."""
    db, log = ["--db", str(out / "case.duckdb")], ["--log", str(out / "run_log.jsonl")]
    who = ["--cik", str(CIK), "--as-of", AS_OF]
    root, base = ["--run-root", str(out / BASE)], ["--assumptions", f"configs/assumptions/{BASE}.toml"]
    steps = [("build", 0, ["build", *db, "--companyfacts", str(CASE / FACTS), "--submissions", str(CASE / SUBMISSIONS),
                           "--overrides", "data/curated/overrides.csv", "--from-year", "2019",
                           "--frb", str(CASE / H15), "--ust", str(CASE / HQM)])]  # fmt: skip
    for name in (BASE, *STRESSES):
        steps.append((f"run {name}", 0 if name == BASE else 2,
                      ["workbook", *db, *who, "--assumptions", f"configs/assumptions/{name}.toml",
                       "--out", str(out / name)]))  # fmt: skip
    kept = [x for name in STRESSES for x in ("--run", f"<{name}>")]  # `run` puts the folder in once it is there
    read = {"credit metrics": root, "credit bridge": ["--fiscal-year", str(YEAR)], "credit cfads": root,
            "credit ladder": [], "credit ltm": [], "liquidity quarterly": root, "liquidity covenant": root,
            "liquidity refinancing": root, "liquidity headroom": [*root, *kept], "value wacc": []}  # fmt: skip
    steps += [(name, 0, [*name.split(), *db, *who, *more, *log]) for name, more in read.items()]
    steps.append(("credit risk", 0, ["credit", "risk", *who, *log]))
    gated = {"value dcf": [], "value bridge": [], "value grid wacc-growth": ["--grid", "wacc-growth"],
             "value grid margin-growth": ["--grid", "margin-growth"]}  # fmt: skip
    return steps + [(name, 0, [*name.split()[:2], *more, *db, *who, *base, *root, *log])
                    for name, more in gated.items()]  # fmt: skip


def run_folder(out: Path, name: str) -> Path:
    folders = sorted((out / name / "runs").glob("*"))
    if len(folders) != 1:
        raise ValueError(f"{name}: {len(folders)} run folders, one expected")
    return folders[0]


@dataclass
class Report:
    out: Path
    started: float = field(default_factory=time.time)
    lines: list[str] = field(default_factory=list)  # what the command prints
    problems: list[str] = field(default_factory=list)
    checksums: dict[str, dict] = field(default_factory=dict)
    reports: dict[str, str] = field(default_factory=dict)

    def save(self, code: dict) -> Path:
        """The record of this reproduction: where it ran, what came out, and every problem."""
        record = {"same": not self.problems, "problems": self.problems, "checksums": self.checksums,
                  "reports": self.reports, "code": {k: code.get(k) for k in ("state", "commit")},
                  "platform": platform.platform(), "machine": platform.machine(),
                  "packages": runrecord.package_versions(), "seconds": round(time.time() - self.started, 1),
                  "index_sha256": hashlib.sha256(INDEX.read_bytes()).hexdigest()}  # fmt: skip
        path = self.out / "report.json"
        path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
        return path


def public_files(root: Path = Path(".")) -> list[str]:
    """Problems of the public files: the manifest and the index are the ones this code names; each file is named in the
    manifest, there, and has the hash given there; the log lines are as they were logged; and the index names the whole
    case (`index_problems`)."""
    problems = [f"{path}: not the file this version of the code names" for path, sha256 in PINS.items()
                if hashlib.sha256((root / path).read_bytes()).hexdigest() != sha256]  # fmt: skip
    if problems:
        return problems
    named = json.loads((root / MANIFEST).read_text())["files"]
    there = {p.name for p in (root / CASE).iterdir() if p.name != MANIFEST.name and not p.name.startswith(".")}
    problems += [
        f"{CASE / n}: {'not in the manifest' if n in there else 'missing'}" for n in sorted(there ^ set(named))
    ]
    for name in sorted(there & set(named)):
        if hashlib.sha256((root / CASE / name).read_bytes()).hexdigest() != named[name]["sha256"]:
            problems.append(f"{CASE / name}: not the file its manifest describes")
    index = json.loads((root / INDEX).read_text())
    if hashlib.sha256((root / EXTRACT).read_bytes()).hexdigest() != index["extract_sha256"]:
        problems.append(f"{EXTRACT}: not the file {INDEX.name} describes")
    forecasts = {f"{name}.csv": f for name, f in index["forecasts"].items()}
    there = {p.name for p in (root / FORECASTS).iterdir() if not p.name.startswith(".")}
    for name in sorted(there | set(forecasts)):
        path = root / FORECASTS / name
        if name not in there or name not in forecasts:
            problems.append(f"{FORECASTS / name}: {'not in the index' if name in there else 'missing'}")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != forecasts[name]["sha256"]:
            problems.append(f"{FORECASTS / name}: not the approved run's file")
        elif forecast_checksum(path) != forecasts[name]["checksum"]:
            problems.append(f"{FORECASTS / name}: {INDEX.name} does not give its checksum")
    try:
        entries = extract_entries(root / EXTRACT, index["cut_lines"])
    except ValueError as exc:
        return [*problems, str(exc)]
    if entries != set(index["entries"]):
        return [*problems, f"{EXTRACT}: its entries are not those {INDEX.name} lists"]
    return problems + index_problems(index, runlog.read_log(root / EXTRACT))


def index_problems(index: dict, lines: tuple[dict, ...]) -> list[str]:
    """What the index leaves out or gets wrong: it must name all six forecasts, by the runs that the approved headroom
    compares, and one approved entry of its own command for every step that logs a result (Codex BAU3)."""
    names = {e["entry_id"]: e["command"] for e in lines if "command" in e}
    steps = {name for name, _, argv in commands(Path("out")) if "--log" in argv}
    wrong = [
        f"the entry of {i[:12]} is a {names.get(i)}" for i, name in index["entries"].items() if names.get(i) != name
    ]
    wrong += [f"it does not name the results of the case, or names others: {name}"
              for name in sorted(steps ^ set(index["results"]))]  # fmt: skip
    wrong += [f"the entry for {name} is another command's" for name, r in index["results"].items()
              if names.get(r["entry"]) != name]  # fmt: skip
    if list(index["forecasts"]) != [BASE, *STRESSES]:
        wrong.append("it does not name the six forecasts of the case")
    elif not wrong:
        headroom = index["results"]["liquidity headroom"]["entry"]
        (line,) = [e for e in lines if e["entry_id"] == headroom]
        if [f["approved_run"] for f in index["forecasts"].values()] != [c["run_id"] for c in line["result"]["columns"]]:
            wrong.append("its forecasts are not of the runs that the approved headroom compares")
    wrong += [f"{name} needs an entry that is not here" for name, wanted in index["reports"].items()
              if not wanted or not set(wanted) <= set(names)]  # fmt: skip
    if not index["reports"]:
        wrong.append("it names no report to check")
    return [f"{INDEX}: {what}" for what in wrong]


def cut_places(x: object, path: str = "") -> list[str]:
    """The places in a line from which a private folder was cut."""
    if isinstance(x, dict | list):
        pairs = ((f"{path}.{k}" if path else k, v) for k, v in x.items()) if isinstance(x, dict) else (
            (f"{path}[{i}]", v) for i, v in enumerate(x))  # fmt: skip
        return [p for at, v in pairs for p in cut_places(v, at)]
    return [path] if isinstance(x, str) and CUT in x else []


def extract_entries(path: Path, cut: dict[str, list[str]]) -> set[str]:
    """The ids in an extract of the run log, after each line was checked against its own hash: a started or evidence
    line against its id, and a result against its hash. The places in the log are not: other lines are left out. A line
    in `cut` has lost a private folder at exactly the places named there, so its id cannot be worked out again; its
    result still has its hash, which the reports that cite it hold as well."""
    started, ids = set(), set()
    for e in runlog.read_log(path):
        ids.add(e["entry_id"])
        short = e["entry_id"][:12]
        if places := cut_places(e):
            if places != cut.get(e["entry_id"]) or any(p.startswith("result") for p in places):
                raise ValueError(f"{path}: the line of {short} is cut where the index does not say so")
            if runlog.result_hash(e["result"]) != e["result_sha256"]:
                raise ValueError(f"{path}: the result of {short} no longer matches its hash")
            continue
        if "result" in e:
            runlog.checked(e)
        if e["event"] == runlog.STARTED:
            started.add(e["entry_id"])
        if e["event"] == runlog.FINISHED:
            if e["entry_id"] not in started:
                raise ValueError(f"{path}: a finished line of {short} without its started one")
        elif runlog.entry_id_of(e) != e["entry_id"]:
            raise ValueError(f"{path}: the line of {short} is not as it was logged")
    return ids


def check_reports(report: Report, index: dict, check: Callable[[Path], list[str]], asked: set[str]) -> None:
    """Every report and committee pack that is here, each figure read again from the extract. The index says which ones
    the extract can prove, and names the others with the reason; one that it does not name, or one to be checked that
    is not here, is a problem. So is a check that read other entries (`asked`) than the index lists for it."""
    here = {p.parent.as_posix() for pattern in REPORTS for p in Path(".").glob(pattern)}
    provable, not_provable = index["reports"], index["reports_not_checked"]
    for name in sorted(here - set(provable) - set(not_provable)):
        report.problems.append(f"{name}: {INDEX.name} does not say whether it can be checked")
    for name in provable:
        asked.clear()
        found = check(Path(name)) if name in here else ["it is not here"]
        if not found and asked != set(provable[name]):
            found = [f"its check read {len(asked)} entries, not the {len(provable[name])} that the index lists"]
        report.reports[name] = "0 problems" if not found else f"{len(found)} problems, the first: {found[0]}"
        report.problems += [f"{name}: {p}" for p in found[:1]]
    for name, why in not_provable.items():
        report.reports[name] = f"{'not checked' if name in here else 'not in this copy'}: {why}"


def run(out: Path, command: Callable[[list[str]], int], check: Callable[[Path], list[str]]) -> Report:
    """The whole reproduction into `out`, a new folder. `command` runs one command line; `check` one report."""
    out.mkdir(parents=True)
    report, index = Report(out), json.loads(INDEX.read_text())
    say = report.lines.append
    report.problems += public_files()
    if report.problems:
        return report
    whole, cut = len(index["entries"]) - len(index["cut_lines"]), len(index["cut_lines"])
    say(f"public files: 4 of 4 match their manifest; {whole} approved entries match their own hashes")
    say(f"  and {cut} matches the hash of its result only: a private folder was cut from its paths")
    folders: dict[str, str] = {}
    for name, expected, argv in commands(out):
        text, code = io.StringIO(), None
        try:
            with contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
                code = command([folders.get(a, a) for a in argv])
            if code == expected and name.startswith("run "):
                folders[f"<{name[4:]}>"] = str(run_folder(out, name[4:]))
        except (Exception, SystemExit) as exc:  # a step that breaks is a finding, not the end of the report
            text.write(f"\n{type(exc).__name__}: {exc}\n")
            code = type(exc).__name__
        (out / f"{name.replace(' ', '_')}.txt").write_text(text.getvalue())
        if code != expected:
            last = (text.getvalue().strip().splitlines() or [""])[-1]
            report.problems.append(f"{name}: exit {code}, {expected} expected: {last}")
            if name == "build" or name.startswith("run "):  # the rest reads what this step should have made
                return report
    with runlog.held(EXTRACT, index["cut_lines"]) as asked:
        compare(report, index)
        check_reports(report, index, check, asked)
    ok = sum(v == "0 problems" for v in report.reports.values())
    say(f"approved reports: {ok} of {len(index['reports'])} checked, each figure read again from the approved entries")
    report.lines += [f"  {n}: {v}" for n, v in report.reports.items() if v != "0 problems"]
    return report


def compare(report: Report, index: dict) -> None:
    """Each forecast and each result against the index, and the index against the approved line itself."""
    for name, approved in index["forecasts"].items():
        new = run_folder(report.out, name) / runrecord.FORECAST
        got = forecast_checksum(new)
        report.checksums[f"forecast {name}"] = {"approved": approved["checksum"], "rebuilt": got}
        if got != approved["checksum"]:  # the same lines in another order also differ, in no field
            fields = [{f"{g}.{line} FY{y}": v for g, line, y, v in forecast_values(p)}
                      for p in (FORECASTS / f"{name}.csv", new)]  # fmt: skip
            report.problems.append(unlike(f"forecast {name}", *fields))
    rebuilt = results(report.out / "run_log.jsonl")
    for name in sorted(set(rebuilt) ^ set(index["results"])):
        report.problems.append(f"{name}: {'not in the index' if name in rebuilt else 'no result'}")
    for name, approved in index["results"].items():
        if name not in rebuilt:
            continue
        old = runlog.result_of(approved["entry"], EXTRACT)["result"]
        if checksum(name, old, approved=True) != approved["checksum"]:
            report.problems.append(f"{name}: {INDEX.name} does not give the checksum of the approved entry")
        try:
            got = checksum(name, rebuilt[name])
        except ValueError as exc:
            report.problems.append(str(exc))
            continue
        report.checksums[name] = {"approved": approved["checksum"], "rebuilt": got, "entry": approved["entry"]}
        if got != approved["checksum"]:
            report.problems.append(unlike(name, canonical(name, old, approved=True), canonical(name, rebuilt[name])))
    for name, c in report.checksums.items():
        same = c["approved"] == c["rebuilt"]
        report.lines.append(f"  {'same     ' if same else 'DIFFERENT'} {c['rebuilt'][:12]}  {name}")
