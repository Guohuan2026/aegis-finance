"""Input perturbation (M2 increment 6a, D-050; VALIDATION §2, Codex U4): change one input in the saved workbook,
recalculate it, and require the outputs that depend on it to move by the amount derived by hand. Each case runs
through every recalculator, which reads a saved file: the test-only evaluator, and the pinned LibreOffice
(increment 6b, D-052, Codex W7), whose saved cached values are read back."""

from collections.abc import Callable
from pathlib import Path

import pytest
from excel_eval import Evaluator
from lo_harness import cached
from model_support import schedule, synthetic_history
from openpyxl import load_workbook
from test_export_excel import history_cell, input_cell, notes, synthetic_set

from aegis.export import excel

Reader = Callable[[str, str], float]


def evaluator(path: Path) -> Reader:
    return Evaluator(load_workbook(path)).value


RECALCULATORS = ("evaluator", pytest.param("libreoffice", marks=pytest.mark.libreoffice))


@pytest.fixture(params=RECALCULATORS)
def recalculate(request) -> Callable[[Path], Reader]:
    """Path -> its values after recalculation: the evaluator's, or those LibreOffice saves in its copy."""
    if request.param == "evaluator":
        return evaluator
    libreoffice = request.getfixturevalue("libreoffice")
    return lambda path: cached(libreoffice.recalculate(path)).value


def perturbed(tmp_path: Path, edit) -> tuple[excel.Built, Path, Path, dict]:
    """The synthetic workbook, a copy with `edit` applied to it, and each output's cell by (sheet, line, year)."""
    history, aset, debt = synthetic_history(), synthetic_set(), schedule(tranches=notes())
    built = excel.build_workbook(history, aset, debt, tmp_path / "model.xlsx")
    wb = load_workbook(built.path)
    edit(wb)
    wb.save(tmp_path / "edited.xlsx")
    cells = {(m.sheet, m.line, m.fiscal_year): m.cell for m in built.manifest}
    return built, built.path, tmp_path / "edited.xlsx", cells


def readers(recalculate, before: Path, after: Path):
    old, new = recalculate(before), recalculate(after)

    def moved(cells: dict, sheet: str, line: str, year: int) -> float:
        cell = cells[(sheet, line, year)]
        return new(sheet, cell) - old(sheet, cell)

    return old, new, moved


def test_one_more_point_of_growth_moves_revenue_by_one_percent_of_the_base(tmp_path, recalculate):
    # FY2025 growth 5% -> 6%: FY2025 revenue moves by 1% of the base year's (1,000), FY2026's by 1.02 times that.
    def edit(wb):
        input_cell(wb, "revenue_growth", 2025).value = 0.06

    _, before, after, cells = perturbed(tmp_path, edit)
    _, _, moved = readers(recalculate, before, after)
    assert moved(cells, "IS", "revenue", 2025) == pytest.approx(0.01 * 1000.0, abs=1e-9)
    assert moved(cells, "IS", "revenue", 2026) == pytest.approx(0.01 * 1000.0 * (1 - 0.02), abs=1e-9)


def test_a_tax_rate_change_moves_tax_and_net_income_by_the_change_times_pre_tax_income(tmp_path, recalculate):
    # Interest is on opening balances, so a FY2025 tax-rate change leaves FY2025 pre-tax income where it was.
    def edit(wb):
        cell = input_cell(wb, "tax_rate", 2025)
        cell.value = cell.value + 0.05

    _, before, after, cells = perturbed(tmp_path, edit)
    old, _, moved = readers(recalculate, before, after)
    pretax = old("IS", cells[("IS", "pretax_income", 2025)])
    assert pretax > 0  # the taxed branch (a loss takes the loss rate)
    assert moved(cells, "IS", "pretax_income", 2025) == 0.0
    assert moved(cells, "IS", "income_tax", 2025) == pytest.approx(-0.05 * pretax, abs=1e-9)
    assert moved(cells, "IS", "net_income", 2025) == pytest.approx(-0.05 * pretax, abs=1e-9)


def test_a_dividend_change_moves_cash_and_equity_by_the_same_amount_while_the_valve_is_idle(tmp_path, recalculate):
    # FY2028: no revolver left to repay and cash far above the minimum, so the year-end step does nothing before or
    # after the edit (Codex U4) and the extra dividend comes out of cash and equity alone.
    def edit(wb):
        cell = input_cell(wb, "dividend_growth", 2028)
        cell.value = cell.value + 0.01

    _, before, after, cells = perturbed(tmp_path, edit)
    old, new, moved = readers(recalculate, before, after)
    for read in (old, new):
        assert read("Valve", cells[("Valve", "draw", 2028)]) == 0.0
        assert read("Valve", cells[("Valve", "repay_revolver", 2028)]) == 0.0
        assert read("Valve", cells[("Valve", "revolver_opening", 2028)]) == 0.0
    change = 0.01 * old("CF", cells[("CF", "dividends", 2027)])  # negative: more paid out
    assert change < 0
    assert moved(cells, "CF", "dividends", 2028) == pytest.approx(change, abs=1e-9)
    assert moved(cells, "BS", "cash", 2028) == pytest.approx(change, abs=1e-9)
    assert moved(cells, "BS", "total_equity", 2028) == pytest.approx(change, abs=1e-9)
    assert moved(cells, "IS", "net_income", 2028) == 0.0


def test_a_history_value_reaches_the_forecast_through_the_base_column(tmp_path, recalculate):
    # Codex U3: the base year's revenue lives on the History sheet only; 10 more there is 10.5 more in FY2025
    # (growth 5%) and 10 more in the base column, without a rebuild.
    def edit(wb):
        cell = history_cell(wb, "revenue", 2024)
        cell.value = cell.value + 10.0

    _, before, after, cells = perturbed(tmp_path, edit)
    _, _, moved = readers(recalculate, before, after)
    assert moved(cells, "IS", "revenue", 2024) == pytest.approx(10.0, abs=1e-12)
    assert moved(cells, "IS", "revenue", 2025) == pytest.approx(10.0 * 1.05, abs=1e-9)
