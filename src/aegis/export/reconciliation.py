"""The reconciliation report of a published run (M2 increment 7b, D-054; Codex X5, Y1, Y2, Y4, Y6).

`aegis workbook --reconcile` recalculates the staged workbook with the pinned LibreOffice and compares its cached
values with the engine's, cell by cell, through keys the run's own files name: the manifest's sheet, line and year
against `model.forecast.csv` (group, line, year), and the base year's links against the history the run record
pins. No label logic is shared with the tests. The scope is stated, not implied (Codex Y2): the statements and the
valve are compared; the short-term tiers, the notes, the repurchase bridge, the Checks sheet and the Inputs counts
are listed as out of scope, and a pass reads "passed for reported scope". Workbook health is reported apart from the
numbers (Y6).
"""

from __future__ import annotations

import csv
import math
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass

REPORT, RECALCULATED = "model.reconciliation.csv", "model.recalculated.xlsx"
FIELDS = ("group", "sheet", "cell", "line", "fiscal_year", "key_source", "engine", "workbook", "residual",
          "tolerance", "status")  # fmt: skip
ABS_FLOOR, REL = 1e-6, 1e-12  # VALIDATION §3, Excel vs Python, currency lines ($ millions)
PASSED, FAILED, NOT_RUN = "passed for reported scope", "failed", "not run"
IN_SCOPE = ("IS", "BS", "CF", "VALVE")  # Codex Y2: what the run's files key unambiguously
OUT_OF_SCOPE = {"TIERS": "short-term tiers (Valve sheet)", "NOTES": "the notes (Debt sheet)",
                "VALVE_STEPS": "the valve's intermediate rows, which the engine does not publish",
                "BRIDGE": "the repurchase bridge", "CHECKS": "the Checks sheet's flags",
                "COUNTS": "the Inputs sheet's flag counts"}  # fmt: skip
SHEET_GROUP = {"IS": "IS", "BS": "BS", "CF": "CF", "Debt": "NOTES", "Bridge": "BRIDGE", "Checks": "CHECKS",
               "Inputs": "COUNTS"}  # fmt: skip
REPORTED = "reported:"  # a base-year total as the filing reports it (the History sheet's own line)


def group_of(sheet: str, line: str, valve_lines: set[str] | frozenset = frozenset()) -> str:
    """The output group of a manifest cell. On the Valve sheet, the tier rows ("commercial_paper:due") are TIERS,
    and a row the engine's valve table does not name (an intermediate step, such as "to_expiry") is VALVE_STEPS."""
    if sheet == "Valve":
        return "TIERS" if ":" in line else "VALVE" if line in valve_lines else "VALVE_STEPS"
    return SHEET_GROUP.get(sheet, sheet.upper())


def tolerance(a: float, b: float) -> float:
    return ABS_FLOOR + REL * max(abs(a), abs(b))


def _text(x: float | None) -> str:
    return "" if x is None else repr(float(x))


@dataclass(frozen=True)
class Cell:
    sheet: str
    cell: str
    line: str
    fiscal_year: int | None


def reconcile(cells: list[Cell], forecast: list[dict], history: list[dict], base_year: int,
              value: Callable[[str, str], float]) -> tuple[list[dict], dict]:  # fmt: skip
    """One report row per formula cell, plus one per in-scope engine value no cell holds; and the summary by group.
    `value(sheet, cell)` reads the recalculated workbook (raising ValueError for no cached number)."""
    engine: dict[tuple[str, str, int], float | None] = {}
    for f in forecast:
        engine[(f["group"], f["line"], int(f["fiscal_year"]))] = float(f["value"]) if f["value"] != "" else None
    pinned = {
        (h["statement"], h["line"], h["fiscal_year"]): h["value"] for h in history if h["fiscal_year"] == base_year
    }
    valve_lines = {line for group, line, _ in engine if group == "VALVE"}
    keyed: list[tuple[Cell, str, tuple | None, str]] = []  # cell, group, key, key source
    for c in cells:
        group = group_of(c.sheet, c.line, valve_lines)
        key, source = None, ""
        if group in IN_SCOPE and c.fiscal_year is not None:
            if (group, c.line, c.fiscal_year) in engine:
                key, source = (group, c.line, c.fiscal_year), "forecast"
            elif c.fiscal_year == base_year and group in ("IS", "BS", "CF"):
                line = c.line.removeprefix(REPORTED)
                if (group, line, base_year) in pinned:
                    key, source = ("HISTORY", group, line, base_year), "history"
        keyed.append((c, group, key, source))
    uses = Counter(k for _, _, k, _ in keyed if k is not None)
    rows, held = [], set()
    for c, group, key, source in keyed:
        row = {"group": group, "sheet": c.sheet, "cell": c.cell, "line": c.line,
               "fiscal_year": "" if c.fiscal_year is None else c.fiscal_year, "key_source": source,
               "engine": "", "workbook": "", "residual": "", "tolerance": ""}  # fmt: skip
        if group not in IN_SCOPE:
            rows.append(row | {"status": "out of scope"})
            continue
        if key is None:
            rows.append(row | {"status": "unmatched"})  # an in-scope cell no engine value keys
            continue
        held.add(key)
        if uses[key] > 1:
            rows.append(row | {"status": "duplicate"})
            continue
        expected = pinned[key[1:]] if source == "history" else engine[key]
        try:
            got = value(c.sheet, c.cell)
        except ValueError:
            rows.append(row | {"engine": _text(expected), "status": "fail"})
            continue
        if expected is None or math.isnan(got):
            rows.append(row | {"engine": _text(expected), "workbook": _text(got), "status": "fail"})
            continue
        residual, allowed = abs(got - expected), tolerance(got, expected)
        status = "pass" if residual <= allowed else "fail"
        rows.append(row | {"engine": _text(expected), "workbook": _text(got), "residual": _text(residual),
                           "tolerance": _text(allowed), "status": status})  # fmt: skip
    for key, v in sorted(engine.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        if key[0] in IN_SCOPE and key not in held:
            rows.append({"group": key[0], "sheet": "", "cell": "", "line": key[1], "fiscal_year": key[2],
                         "key_source": "forecast", "engine": _text(v), "workbook": "", "residual": "",
                         "tolerance": "", "status": "missing"})  # fmt: skip
    return rows, summarize(rows)


def summarize(rows: list[dict]) -> dict:
    """Counts by group and status, the largest residual compared (None when nothing was), and the coverage."""
    groups: dict[str, dict] = defaultdict(lambda: Counter())
    largest: dict[str, float | None] = {}
    for r in rows:
        groups[r["group"]][r["status"]] += 1
        if r["residual"] != "":
            largest[r["group"]] = max(largest.get(r["group"]) or 0.0, float(r["residual"]))
    out = {}
    for g in sorted(groups):
        n = groups[g]
        compared = n["pass"] + n["fail"]
        out[g] = {"in_scope": g in IN_SCOPE, "cells": sum(v for k, v in n.items() if k != "missing"),
                  "compared": compared, "passed": n["pass"], "failed": n["fail"], "unmatched": n["unmatched"],
                  "duplicates": n["duplicate"], "missing": n["missing"], "out_of_scope": n["out of scope"],
                  "largest_residual": largest.get(g)}  # fmt: skip
        if g in OUT_OF_SCOPE:
            out[g]["note"] = f"{OUT_OF_SCOPE[g]}: not reconciled here (covered by the test suite's E4 checks)"
    compared = sum(g["compared"] for g in out.values())
    eligible = sum(g["cells"] for g in out.values())
    bad = sum(g["failed"] + g["unmatched"] + g["duplicates"] + g["missing"] for g in out.values())
    residuals = [g["largest_residual"] for g in out.values() if g["largest_residual"] is not None]
    return {"numbers": PASSED if bad == 0 and compared else FAILED, "compared": compared, "eligible": eligible,
            "problems": bad, "largest_residual": max(residuals) if residuals else None, "groups": out}  # fmt: skip


def write(path, rows: list[dict]) -> None:
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def health_summary(problems: dict[str, list]) -> dict:
    """Workbook health as the run record states it (Codex Y6: apart from the numbers)."""
    first = [list(map(str, p)) for kind in problems for p in problems[kind][:3]]
    clean = not any(problems.values())
    return {"status": "clean" if clean else "problems", "counts": {k: len(v) for k, v in problems.items()},
            "first": first[:10]}  # fmt: skip
