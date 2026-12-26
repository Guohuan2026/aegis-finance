"""Recalculation by the pinned LibreOffice (M2 increments 6b and 7b, D-051, D-052, D-054; Codex W1, W2, W4, Y3).

The pinned LibreOffice (D-051) opens a saved workbook headlessly with a disposable profile, recalculates every
formula and saves a copy, whose cached values are then read back. One harness serves `aegis workbook --reconcile`
and the test suite (whose skip and required modes live in `tests/lo_harness.py`); a version or build other than the
pin is refused.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.formula.tokenizer import Token, Tokenizer

from aegis.export import excel

PINNED_VERSION, PINNED_BUILD = "26.8.3.1", "082986e0cae7a351ff1aec9515dba3c453aec5c0"  # D-051
MAC_APP = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
SOFFICE = "AEGIS_SOFFICE"  # an explicit soffice path (another install, or none: a path that does not exist)
EPOCH = date(1899, 12, 30)  # Excel's day zero (serials after 1900-02-28)
TIMEOUT = 300  # seconds per conversion (Hershey's workbook takes about 2)
FILTER = "xlsx:Calc MS Excel 2007 XML"
ERRORS = ("#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "Err:")
# The disposable profile always recalculates OOXML and ODF files on load, whatever cached values a file carries.
SETTINGS = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema"
           xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Calc/Formula/Load">
  <prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Formula/Load">
  <prop oor:name="ODFRecalcMode" oor:op="fuse"><value>0</value></prop></item>
</oor:items>
"""


def serial(d: date) -> float:
    """A date as an Excel serial number."""
    return float((d - EPOCH).days)


def find() -> Path | None:
    """The soffice binary: AEGIS_SOFFICE if set (absent when that path does not exist), else the macOS
    application, else `soffice` on PATH."""
    if os.environ.get(SOFFICE):
        given = Path(os.environ[SOFFICE])
        return given if given.exists() else None
    if MAC_APP.exists():
        return MAC_APP
    found = shutil.which("soffice")
    return Path(found) if found else None


def seed_profile(profile: Path) -> None:
    (profile / "user").mkdir(parents=True, exist_ok=True)
    (profile / "user" / "registrymodifications.xcu").write_text(SETTINGS)


def _run(soffice: Path, profile: Path, *args: str) -> subprocess.CompletedProcess:
    command = [
        str(soffice),
        f"-env:UserInstallation={profile.as_uri()}",
        "--headless",
        "--norestore",
        "--nologo",
        *args,
    ]
    return subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT)


def version(soffice: Path, profile: Path) -> tuple[str, str]:
    """The version and build `soffice --version` reports ("LibreOffice 26.8.3.1 082986e0...")."""
    words = _run(soffice, profile, "--version").stdout.split()
    if len(words) < 3 or words[0] != "LibreOffice":
        raise ValueError(f"{soffice}: unexpected version output {' '.join(words)!r}")
    return words[1], words[2]


def pinned(profile: Path) -> LibreOffice:
    """The pinned LibreOffice with a disposable profile seeded in `profile`; LookupError when none is found,
    ValueError when it is not the pinned version and build (D-051)."""
    soffice = find()
    if soffice is None:
        raise LookupError(f"LibreOffice is not installed (set {SOFFICE} to its soffice, or install the pin, D-051)")
    seed_profile(profile)
    found = version(soffice, profile)
    if found != (PINNED_VERSION, PINNED_BUILD):
        raise ValueError(f"LibreOffice {found[0]} ({found[1]}) at {soffice}; the pin is {PINNED_VERSION} "
                         f"({PINNED_BUILD}), D-051")  # fmt: skip
    return LibreOffice(soffice, profile, *found)


@dataclass(frozen=True)
class LibreOffice:
    soffice: Path
    profile: Path
    version: str
    build: str

    def recalculate(self, path: Path, out: Path | None = None) -> Path:
        """Open `path`, recalculate it and save a copy in `out` (default: a sibling folder); the copy's path."""
        out = out or path.parent / f"{path.stem}.libreoffice"
        out.mkdir(exist_ok=True)
        done = _run(self.soffice, self.profile, "--convert-to", FILTER, "--outdir", str(out), str(path))
        result = out / f"{path.stem}.xlsx"
        if done.returncode != 0 or not result.exists():
            raise RuntimeError(
                f"LibreOffice did not recalculate {path.name}: exit {done.returncode}; {done.stderr[-500:]}"
            )
        return result


class Cached:
    """A recalculated copy's cached values, read as the evaluator gives them: numbers as floats, dates as serials.
    A missing value, text or a spreadsheet error is refused."""

    def __init__(self, workbook):
        self.workbook = workbook

    def value(self, sheet: str, cell: str) -> float:
        c = self.workbook[sheet][cell]
        v = c.value
        if isinstance(v, datetime):
            return serial(v.date()) + (v - datetime(v.year, v.month, v.day)).total_seconds() / 86400
        if isinstance(v, date):
            return serial(v)
        if isinstance(v, bool):
            return float(v)
        if isinstance(v, int | float) and c.data_type != "e":
            return float(v)
        raise ValueError(f"{sheet}!{cell}: no cached number ({v!r})")


def cached(path: Path) -> Cached:
    return Cached(load_workbook(path, data_only=True))


def tokens(formula: str) -> list[tuple]:
    """A formula's tokens, with only the two spellings LibreOffice changes made equal (Codex W2): numbers compared
    as numbers (1E-06 and 0.000001) and a single-cell range as its cell (D72:D72 and D72). Everything else, the
    $ signs and sheet names included, is compared as written."""
    out = []
    for t in Tokenizer(formula).items:
        if t.type == Token.OPERAND and t.subtype == Token.NUMBER:
            out.append(("number", float(t.value)))
        elif t.type == Token.OPERAND and t.subtype == Token.RANGE:
            sheet, bang, ref = t.value.rpartition("!")
            first, colon, second = ref.partition(":")
            out.append(("range", sheet + bang + (first if colon and first == second else ref)))
        else:
            out.append((t.type, t.subtype, t.value))
    return out


def health(manifest, original: Path, recalculated: Path) -> dict[str, list]:
    """Workbook health after recalculation (VALIDATION §3, Codex W2, W4): the problems found, by kind (all empty
    when healthy). Every sheet is scanned for spreadsheet errors; the formula cells are exactly the manifest's; each
    keeps its formula (as `tokens` compares them) and has a cached result of the expected type: a date where the
    builder formatted one, else a number."""
    return health_of(manifest, load_workbook(original), load_workbook(recalculated),
                     load_workbook(recalculated, data_only=True))  # fmt: skip


def health_of(manifest, ours, theirs, values) -> dict[str, list]:
    """`health` of workbooks that are open: the original, the recalculated copy, and the copy's cached values."""
    listed = {(m.sheet, m.cell) for m in manifest}
    found = {(ws.title, c.coordinate) for ws in theirs for row in ws.iter_rows() for c in row
             if isinstance(c.value, str) and c.value.startswith("=")}  # fmt: skip
    problems: dict[str, list] = {"errors": [], "not_formulas": sorted(listed - found),
                                 "unlisted": sorted(found - listed), "changed": [], "missing": [],
                                 "wrong_type": []}  # fmt: skip
    for ws in values:
        for row in ws.iter_rows():
            for c in row:
                if c.data_type == "e" or (isinstance(c.value, str) and c.value.startswith(ERRORS)):
                    problems["errors"].append((ws.title, c.coordinate, c.value))
    for sheet, cell in sorted(listed & found):
        if tokens(ours[sheet][cell].value) != tokens(theirs[sheet][cell].value):
            problems["changed"].append((sheet, cell, ours[sheet][cell].value, theirs[sheet][cell].value))
        v = values[sheet][cell].value
        is_date = ours[sheet][cell].number_format == excel.DATE_FORMAT
        if v is None:
            problems["missing"].append((sheet, cell))
        elif (
            isinstance(v, bool)
            or (is_date and not isinstance(v, datetime | date))
            or (not is_date and not isinstance(v, int | float))
        ):
            problems["wrong_type"].append((sheet, cell, v))
    return problems
