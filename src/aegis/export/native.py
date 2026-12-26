"""The model workbook in native Excel (E5; M6 increment 6, D-243): what a person sees there, compared with the engine.

LibreOffice recalculates the workbook in the tests (E4). Excel is another program, which reads the file and calculates
in its own way, and VALIDATION §1 wants a person to open, edit and recalculate the workbook there. Three steps:

1. `prepare` copies the workbook of the verified base run twice, byte for byte, into a new folder. Before Excel has
   opened anything, it writes down what must come out: the engine's statements and valve for the set as published and
   for the same set with one input changed, and a short list of cells for the person to read.
2. A person opens the first copy in Excel, compares the listed cells and saves it. Then the second: type the one
   change, compare the cells again, save. Excel stores the value it calculated beside each formula.
3. `check` works out the list again from the run, and refuses another one. Then it reads both saved files. Each must
   name Excel as the program that saved it, no earlier than the time on the list. Its formulas, its number formats and
   its inputs must be the published ones, but for the one change. Its values must be the engine's on the statements and
   the valve, and, on every formula cell, those that the pinned LibreOffice calculates from the same file. Without
   LibreOffice the check is incomplete.

Excel writes the account's name into each file it saves, so the files stay local. The record of `check` names no person,
no folder and no time of its own: a second check of the same files, with the same LibreOffice, gives the same record.
Two things rest on the files' own word: when the list was written, and that Excel saved them. They do not say who worked
in Excel; that stands in the decision log.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import shutil
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree

from openpyxl import Workbook, load_workbook

from aegis.export import excel, recalc, reconciliation
from aegis.model import assumptions as asm
from aegis.model.engine import ModelResult
from aegis.reproduce import number
from aegis.runlog import result_hash
from aegis.runrecord import FORECAST_FIELDS, forecast_rows

OPENED, CHANGED, EXPECTED = "1_open.xlsx", "2_change.xlsx", "expected.json"
FILES = {"opened": OPENED, "changed": CHANGED}
# What the person reads: sheet, line, and the first (0) or the last (-1) forecast year; then the flags raised.
LOOK = (("IS", "revenue", 0), ("IS", "net_income", 0), ("IS", "net_income", -1), ("BS", "total_assets", 0),
        ("BS", "total_liabilities_and_equity", 0), ("BS", "cash", -1))  # fmt: skip
FLAGS = "flags"  # on the Inputs sheet
APPLICATIONS = ("Microsoft Excel", "Microsoft Macintosh Excel")  # openpyxl's name for itself only begins like this
VERSION = re.compile(r"1[2-9]\.\d{4}")  # as Excel writes it: 16.0300
RATIO_FLOOR = 1e-9  # VALIDATION §3, ratios
PASSED, FAILED, INCOMPLETE = "passed", "failed", "incomplete"


@dataclass(frozen=True)
class Change:
    """One input of the assumption set in one forecast year, and its new value."""

    key: str
    year: int
    value: float

    @classmethod
    def parse(cls, text: str) -> Change:
        """`revenue_growth:2026=0.05`"""
        found = re.fullmatch(r"(\w+):(\d{4})=(-?\d+(?:\.\d+)?)", text)
        if not found:
            raise ValueError(f"{text!r}: write a change as input:year=value, such as revenue_growth:2026=0.05")
        return cls(found[1], int(found[2]), float(found[3]))


def moved(aset: asm.AssumptionSet, change: Change, years: tuple[int, ...]) -> asm.AssumptionSet:
    """`aset` with the one change, validated like any set. It is a draft for this check, not a scenario."""
    if change.key not in {a.key for a in aset.assumptions} or change.year not in years:
        raise ValueError(f"no input {change.key!r} in FY{change.year}")
    items = {}
    for a in aset.assumptions:
        values, here = list(a.values), a.key == change.key
        if here:
            if values[years.index(change.year)] == change.value:
                raise ValueError(f"{change.key} FY{change.year} is {change.value:g} already")
            values[years.index(change.year)] = change.value
        items[a.key] = {"values": values, "basis": asm.PENDING if here else a.basis, "source_ref": a.source_ref,
                        "rationale": a.rationale}  # fmt: skip
    return asm.build(cik=aset.cik, scenario=f"{aset.scenario}, one input changed", as_of=aset.as_of,
                     horizon_years=aset.horizon_years, items=items,
                     label="the native Excel check's change; not a scenario")  # fmt: skip


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def input_cell(ws, key: str, year: int) -> str:
    """The Inputs sheet's cell for one input in one forecast year."""
    head = next(c.row for c in ws["A"] if c.value == "assumption")
    column = next((c.column_letter for c in ws[head] if c.value == year), None)
    row = next((c.row for c in ws["A"] if c.row > head and c.value == key), None)
    if column is None or row is None:
        raise ValueError(f"the Inputs sheet has no input {key!r} in FY{year}")
    return f"{column}{row}"


def shown(x: float) -> str:
    """An amount as the workbook's number format shows it (`excel.AMOUNT`)."""
    low, high = (f"{x + side * reconciliation.tolerance(x, x):,.1f}" for side in (-1, 1))
    if low != high:
        raise ValueError(f"{x!r} is too near a rounding step to be read from the screen; take another change")
    return low


@dataclass(frozen=True)
class Published:
    """A published run, after its files were compared with the hashes in its record."""

    record: dict
    path: Path  # the workbook's file
    cells: tuple[excel.FormulaCell, ...]
    forecast: list[list]  # the engine's values, as `runrecord.forecast_rows` gives them
    workbook: Workbook


def published(run: Path) -> Published:
    record = json.loads((run / "model.run.json").read_text())
    parts = (record["workbook"], record["manifest"], record["sidecars"]["forecast"])
    for part in parts:
        if _sha256(run / part["file"]) != part["sha256"]:
            raise ValueError(f"{run / part['file']}: not the file its run record describes")
    workbook, manifest, forecast = (run / part["file"] for part in parts)
    with manifest.open(newline="") as fh:
        cells = tuple(excel.FormulaCell(r["sheet"], r["cell"], r["line"],
                                        int(r["fiscal_year"]) if r["fiscal_year"] else None)
                      for r in csv.DictReader(fh))  # fmt: skip
    with forecast.open(newline="") as fh:
        rows = [[r["group"], r["line"], int(r["fiscal_year"]), r["value"]] for r in csv.DictReader(fh)]
    return Published(record, workbook, cells, rows, load_workbook(workbook))


def reading_list(run: Published, engine: dict[str, list[list]]) -> list[dict]:
    """The cells for the person to read, and the text each file must show there: the engine's values, as the cells'
    own number format rounds them."""
    at = {(c.sheet, c.line, c.fiscal_year): c.cell for c in run.cells}
    values = {name: {tuple(r[:3]): float(r[3]) for r in rows if r[3] != ""} for name, rows in engine.items()}
    years = sorted({year for sheet, _, year in values["opened"] if sheet == "IS"})
    look = []
    for sheet, line, i in LOOK:
        key = (sheet, line, years[i])
        if (found := run.workbook[sheet][at[key]].number_format) != excel.AMOUNT:
            raise ValueError(f"{sheet}!{at[key]} has the number format {found}, not that of an amount")
        look.append({"sheet": sheet, "cell": at[key], "line": line, "fiscal_year": years[i],
                     **{name: shown(v[key]) for name, v in values.items()}})  # fmt: skip
    return [*look, {"sheet": "Inputs", "cell": at[("Inputs", FLAGS, None)], "line": FLAGS, "fiscal_year": None,
                    "opened": "0", "changed": "0"}]  # fmt: skip


def compared(rows: list) -> list[list]:
    """The engine's values that a cell of the workbook must hold: the statements and the valve, not the debt table."""
    return [list(r) for r in rows if r[0] in reconciliation.IN_SCOPE]


def checksum(rows: list) -> str:
    """The engine's values by checksum, with ten significant digits as in `aegis reproduce` (METHODOLOGY §38.3)."""
    return result_hash([[sheet, line, str(year), number(float(v), True)] for sheet, line, year, v in rows if v != ""])


def content_checksum(path: Path) -> str:
    """The workbook's content hash with ten significant digits, for a comparison on another machine."""
    return excel.content_hash(path, lambda x: repr(number(x)))


def prepare(run: Path, aset: asm.AssumptionSet, project: Callable[[asm.AssumptionSet], ModelResult], change: Change,
            out: Path) -> dict:  # fmt: skip
    """The two copies and what must come out, in the new folder `out`. `project` runs the engine on a set."""
    of = published(run)
    record, results = of.record, {"opened": project(aset)}
    if results["opened"].input_hash != record["input_hash"]:
        raise ValueError(f"run {record['run_id']} was not made from these inputs")
    years = results["opened"].years
    results["changed"] = project(moved(aset, change, years))
    for name, model in results.items():
        if (model.checks.status != "pass").any():
            raise ValueError(f"the engine's checks do not all pass for the set as {name}; take another change")
    if checksum(forecast_rows(results["opened"])) != checksum(of.forecast):
        raise ValueError(f"the engine gives other values today than in run {record['run_id']}")
    engine = {name: compared(forecast_rows(m)) for name, m in results.items()}
    inputs, look = of.workbook["Inputs"], reading_list(of, engine)
    cell = input_cell(inputs, change.key, change.year)
    out.mkdir(parents=True)
    for file in FILES.values():
        shutil.copyfile(of.path, out / file)
    expected = {
        "prepared_at": datetime.now(UTC).isoformat(timespec="seconds"), "run": str(run), "run_id": record["run_id"],
        "cik": record["cik"], "as_of": record["as_of"], "workbook_sha256": record["workbook"]["sha256"],
        "change": {"input": change.key, "fiscal_year": change.year, "cell": f"Inputs!{cell}",
                   "from": inputs[cell].value, "to": change.value},
        "look": look, "engine": engine,
    }  # fmt: skip
    (out / EXPECTED).write_text(json.dumps(expected, indent=1) + "\n")
    return expected


def saved_by(path: Path) -> dict:
    """The program that saved the file last and when, as the file says; never the account's name it also holds."""
    with zipfile.ZipFile(path) as z:
        app, core, book = (ElementTree.fromstring(z.read(name)) for name in
                           ("docProps/app.xml", "docProps/core.xml", "xl/workbook.xml"))  # fmt: skip

    def text(root, name: str) -> str:
        return next((e.text or "" for e in root.iter() if e.tag.rpartition("}")[2] == name), "")

    calc = next((e for e in book.iter() if e.tag.rpartition("}")[2] == "calcPr"), None)
    return {"application": text(app, "Application"), "version": text(app, "AppVersion"),
            "calculation_engine": "" if calc is None else calc.get("calcId", ""),
            "saved_at": text(core, "modified")}  # fmt: skip


def _same(a: object, b: object) -> bool:
    """Two typed values: a number may differ in its last bits, because Excel writes it again in its own way. TRUE and
    FALSE are no numbers."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return math.isclose(a, b, rel_tol=1e-15)
    return a == b


def typed_changes(old: Workbook, new: Workbook) -> list[dict]:
    """Every cell that holds no formula in the original and has another value in the saved file, and any new cell."""
    if old.sheetnames != new.sheetnames:
        raise ValueError(f"the sheets are {new.sheetnames}, not those of the original")
    out = []
    for ws in old.worksheets:
        before, after = ({c.coordinate: c.value for row in w.iter_rows() for c in row if c.value is not None}
                         for w in (ws, new[ws.title]))  # fmt: skip
        for cell in sorted(before.keys() | after.keys()):
            a, b = before.get(cell), after.get(cell)
            if not (isinstance(a, str) and a.startswith("=")) and not _same(a, b):
                out.append({"cell": f"{ws.title}!{cell}", "from": a, "to": b})
    return out


def other_formats(old: Workbook, new: Workbook) -> list[str]:
    """The cells with another number format than in the original. Excel writes the sign - as \\-, which is the same."""

    def of(cell) -> str:
        return cell.number_format.replace("\\-", "-")

    return [f"{ws.title}!{c.coordinate} ({of(new[ws.title][c.coordinate])})" for ws in old.worksheets
            for row in ws.iter_rows() for c in row
            if c.value is not None and of(c) != of(new[ws.title][c.coordinate])]  # fmt: skip


def _allowed(number_format: str, a: float, b: float) -> float:
    """How far two programs may differ in a cell (VALIDATION §3): an amount, a ratio, or a date, count or flag."""
    if number_format == excel.AMOUNT:
        return reconciliation.tolerance(a, b)
    if number_format in (excel.DATE_FORMAT, "0"):
        return 0.0
    return RATIO_FLOOR + reconciliation.REL * max(abs(a), abs(b))


def like_libreoffice(cells: tuple[excel.FormulaCell, ...], original: Workbook, ours: recalc.Cached,
                     theirs: recalc.Cached) -> dict:  # fmt: skip
    """Excel's stored value of every formula cell against LibreOffice's own result for the same file."""
    largest, wrong = 0.0, []
    for c in cells:
        try:
            a, b = ours.value(c.sheet, c.cell), theirs.value(c.sheet, c.cell)
        except ValueError as exc:
            wrong.append(str(exc))
            continue
        largest = max(largest, abs(a - b))
        if not abs(a - b) <= _allowed(original[c.sheet][c.cell].number_format, a, b):
            wrong.append(f"{c.sheet}!{c.cell} ({c.line}): Excel {a!r}, LibreOffice {b!r}")
    return {"compared": len(cells), "largest_difference": largest, "problems": wrong}


def trusted_list(expected: dict, run: Published) -> tuple[list[dict], dict[str, list[list]]]:
    """The cells to read and the engine's values, worked out again from the run and compared with those that `prepare`
    wrote. The engine's values with the one change are taken from the list: each must be the one that Excel stored,
    which must be LibreOffice's. What nothing is compared with is left out."""
    record, change, inputs = run.record, expected["change"], run.workbook["Inputs"]
    engine = {name: compared(expected["engine"][name]) for name in FILES}

    def hold(what: str, ours: object, written: object) -> None:
        if ours != written:
            raise ValueError(f"{EXPECTED} does not hold the {what} of run {record['run_id']}")

    hold("workbook", record["workbook"]["sha256"], expected["workbook_sha256"])
    hold("name, company and date", *([r[k] for k in ("run_id", "cik", "as_of")] for r in (record, expected)))
    hold("engine's values", checksum(compared(run.forecast)), checksum(engine["opened"]))
    hold("lines and years", *([r[:3] for r in rows] for rows in engine.values()))
    cell = input_cell(inputs, change["input"], change["fiscal_year"])
    hold("input to change", [f"Inputs!{cell}", inputs[cell].value], [change["cell"], change["from"]])
    look = reading_list(run, engine)
    hold("cells to read", look, expected["look"])
    return look, engine


def misread(look: list[dict], name: str, values: recalc.Cached) -> list[str]:
    """The listed cells whose stored value would not show the text that the person was asked to compare."""
    out = []
    for row in look:
        try:
            x = values.value(row["sheet"], row["cell"])
            text = f"{x:.0f}" if row["line"] == FLAGS else shown(x)
        except ValueError as exc:
            text = str(exc)
        if text != row[name]:
            out.append(f"{row['sheet']}!{row['cell']} shows {text}, the list says {row[name]}")
    return out


def check(folder: Path, run: Path, lo: recalc.LibreOffice | None, work: Path) -> dict:
    """The record of the check. `work` is a scratch folder for LibreOffice's copies. Nothing in the record comes from
    the clock, and nothing in it names a person or a folder."""
    expected, of = json.loads((folder / EXPECTED).read_text()), published(run)
    (look, engine), book, files, problems = trusted_list(expected, of), of.record["workbook"], {}, []
    for name, file in FILES.items():
        if _sha256(folder / file) == book["sha256"]:
            problems.append(f"{file}: it was not saved in Excel yet")
            continue
        values = recalc.cached(folder / file)
        files[name], wrong = _check_file(name, folder / file, values, of, expected | {"look": look, "engine": engine})
        if lo is not None:
            (work / name).mkdir(parents=True)
            source = Path(shutil.copyfile(folder / file, work / name / file))
            theirs = recalc.cached(lo.recalculate(source, work / name / "out"))
            other = like_libreoffice(of.cells, of.workbook, values, theirs)
            wrong += [f"not LibreOffice's value: {p}" for p in other.pop("problems")[:3]]
            files[name]["libreoffice"] = {"version": lo.version, **other}
        problems += [f"{file}: {w}" for w in wrong]
    return {"check": "the model workbook in native Excel",
            "status": FAILED if problems else PASSED if lo is not None else INCOMPLETE,
            "workbook": {"run_id": of.record["run_id"], **{k: book[k] for k in ("sha256", "content_sha256")},
                         "content_checksum": content_checksum(of.path)},
            "list_sha256": _sha256(folder / EXPECTED), "prepared_at": expected["prepared_at"],
            "change": expected["change"],
            "look": [{**r, "number_format": of.workbook[r["sheet"]][r["cell"]].number_format} for r in look],
            "engine_checksum": {name: checksum(rows) for name, rows in engine.items()}, "files": files,
            "problems": problems}  # fmt: skip


def _check_file(name: str, path: Path, values: recalc.Cached, of: Published,
                expected: dict) -> tuple[dict, list[str]]:  # fmt: skip
    """One saved file: which program saved it and when, its formulas, formats and inputs, and its values against the
    engine's."""
    by, saved, original, cells, wrong = saved_by(path), load_workbook(path), of.workbook, of.cells, []
    if by["application"] not in APPLICATIONS or not VERSION.fullmatch(by["version"]):
        wrong.append(f"saved by {by['application'] or 'an unnamed program'} {by['version']}, not by Excel")
    elif datetime.fromisoformat(by["saved_at"]) < datetime.fromisoformat(expected["prepared_at"]):
        wrong.append(f"saved at {by['saved_at']}, before the expected values were written")
    health = recalc.health_of(cells, original, saved, values.workbook)
    wrong += [f"{kind}: {', '.join(map(str, found[:3]))}" for kind, found in health.items() if found]
    typed = typed_changes(original, saved)
    if formats := other_formats(original, saved):
        wrong.append(f"another number format: {', '.join(formats[:3])}, {len(formats)} in all")
    planned = {expected["change"]["cell"]: expected["change"]["to"]} if name == "changed" else {}
    if {t["cell"] for t in typed} != set(planned) or not all(_same(t["to"], planned[t["cell"]]) for t in typed):
        wrong.append(f"typed: {typed or 'nothing'}; expected: {planned or 'nothing'}")
    history = of.record["inputs"]["history"]
    rows, summary = reconciliation.reconcile(
        [reconciliation.Cell(c.sheet, c.cell, c.line, c.fiscal_year) for c in cells],
        [dict(zip(FORECAST_FIELDS, r, strict=True)) for r in expected["engine"][name]], history,
        max(h["fiscal_year"] for h in history), values.value)  # the history ends with the opening year  # fmt: skip
    bad = [r for r in rows if r["status"] not in ("pass", "out of scope")]
    wrong += [f"{r['sheet']}!{r['cell']} ({r['line']} FY{r['fiscal_year']}): the engine has {r['engine']}, Excel "
              f"{r['workbook'] or 'no number'} ({r['status']})" for r in bad[:3]]  # fmt: skip
    if bad[3:]:
        wrong.append(f"and {len(bad) - 3} more cells that are not the engine's")
    wrong += misread(expected["look"], name, values)
    engine = {"compared": summary["compared"], "largest_difference": summary["largest_residual"]}
    return {"sha256": _sha256(path), "saved_by": by, "formulas": len(cells), "typed": typed, "engine": engine}, wrong
