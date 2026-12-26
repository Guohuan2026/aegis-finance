"""Valuation grids: value per share across WACC x g and gross margin x revenue growth (M3 increment 6, slice 6e;
D-097).

Each cell is the full valuation of slices 6c and 6d, value per share at the valuation date:

- WACC x g holds the run fixed and moves the discount rate by -1, -0.5, 0, +0.5 and +1 point around the computed
  WACC and terminal growth over 1.5% to 3.5% (RONIC unchanged);
- gross margin x revenue growth moves each driver by -2 to +2 points, sustained in every forecast year (the
  sensitivity steps of D-037 and D-039), re-projects the model for each cell and reruns the quarterly stub, FCFF, the
  DCF at the base WACC, g and RONIC, and the bridge. A shocked set is a draft (`judgment:pending`): it is never saved
  or frozen and its cells are not scenarios. Before any cell, the unshocked re-projection must reproduce the verified
  run's forecast exactly.

A cell the valuation refuses (growth at or above WACC, a driver out of its range, a non-positive equity) is shown as
a dash with its reason, never clipped.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from aegis.model import assumptions as asm
from aegis.model import sensitivity
from aegis.model.engine import ModelResult
from aegis.runrecord import forecast_rows

WACC_STEPS = (-0.01, -0.005, 0.0, 0.005, 0.01)
GROWTHS = (0.015, 0.02, 0.025, 0.03, 0.035)
MARGIN, REVENUE = "gross_margin", "revenue_growth"
MARGIN_STEPS = REVENUE_STEPS = (-0.02, -0.01, 0.0, 0.01, 0.02)
NAMES = ("wacc-growth", "margin-growth")


@dataclass(frozen=True)
class Cell:
    value: float | None  # value per share, $; None when refused
    note: str = ""


@dataclass(frozen=True)
class Grid:
    name: str
    row_label: str
    col_label: str
    rows: tuple[float, ...]
    cols: tuple[float, ...]
    cells: tuple[tuple[Cell, ...], ...]

    @property
    def refused(self) -> tuple[tuple[float, float, str], ...]:
        return tuple((r, c, x.note) for r, row in zip(self.rows, self.cells, strict=True)
                     for c, x in zip(self.cols, row, strict=True) if x.value is None)  # fmt: skip


def build(name: str, row_label: str, col_label: str, rows: tuple[float, ...], cols: tuple[float, ...],
          cell: Callable[[float, float], float]) -> Grid:  # fmt: skip
    """`cell(row, col)` for every pair; a ValueError becomes a refused cell with its message."""
    out = []
    for r in rows:
        line = []
        for c in cols:
            try:
                line.append(Cell(cell(r, c)))
            except ValueError as exc:
                line.append(Cell(None, str(exc)))
        out.append(tuple(line))
    return Grid(name, row_label, col_label, tuple(rows), tuple(cols), tuple(out))


def shocked_set(aset: asm.AssumptionSet, margin_step: float, revenue_step: float) -> asm.AssumptionSet:
    """`aset` with gross margin and revenue growth moved in every forecast year; a zero step leaves a driver alone,
    so the unshocked cell is the set itself."""
    out = aset
    for key, step in ((MARGIN, margin_step), (REVENUE, revenue_step)):
        if step:
            out = sensitivity.shocked(out, key, step)
    return out


def forecast_of(result: ModelResult) -> dict[tuple[str, str, int], float]:
    """The projection in the run's forecast-file form, (group, line, year) -> $m, at the precision it is written."""
    return {(g, line, y): float(v) for g, line, y, v in forecast_rows(result)}


def require_reproduces(projected: dict[tuple[str, str, int], float], run: dict[tuple[str, str, int], float]) -> None:
    """Refuse unless the unshocked re-projection equals the verified run's forecast line for line."""
    if set(projected) != set(run):
        extra = sorted(set(projected) ^ set(run))[:3]
        raise ValueError(f"the re-projection and the run do not have the same lines (first: {extra})")
    diff = [k for k in sorted(run) if projected[k] != run[k]]
    if diff:
        k = diff[0]
        raise ValueError(f"the re-projection does not reproduce the run: {k} is {projected[k]} not {run[k]} "
                         f"({len(diff)} values differ)")  # fmt: skip
