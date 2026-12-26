"""The workbook's historical columns (M2 increment 6a, D-050; VALIDATION §2): the History sheet holds every value of
the history, ties out to the printed 10-Ks of the filings it names, and is the one copy the base column links to
(Codex U2, U3, U6). Recomputed with the test-only evaluator; test_libreoffice.py repeats both checks on the copy
LibreOffice saves (D-052)."""

import csv
from dataclasses import replace
from datetime import datetime

import pytest
import test_model_hsy as fx
from excel_eval import Evaluator
from model_support import schedule, synthetic_history
from test_export_excel import build, history_cell, notes, reconcile_all, sheet_rows, synthetic_set
from test_model_hsy import hsy, model_nov  # noqa: F401  (fixtures)

from aegis.export import excel
from aegis.model import engine
from aegis.standardize.statements import load_line_items


def check_history_sheet(wb, history) -> int:
    """Every value, balance-sheet date and filing of the history on the History sheet, and nothing else; the
    number of values."""
    ws, items = wb["History"], load_line_items()
    years, lines = excel.history_rows(history)
    first = excel.HISTORY_FIRST_YEAR_COLUMN
    assert [ws.cell(2, c).value for c in range(first, first + len(years))] == list(years)
    assert ws.cell(2, first + len(years)).value is None
    rows = sheet_rows(wb, "History")
    assert list(rows)[2:] == [excel.PERIOD_END, *(excel.ACCESSION + s for s in excel.SHEETS), *lines]
    for c, year in enumerate(years, start=first):
        end = ws.cell(rows[excel.PERIOD_END], c).value
        want = history.period_end.get(year)
        want = want.date() if isinstance(want, datetime) else want
        assert (end.date() if isinstance(end, datetime) else end) == want, year
        for s in excel.SHEETS:
            assert ws.cell(rows[excel.ACCESSION + s], c).value == history.accession.get((s, year), "none")
    values = 0
    for line in lines:
        assert ws.cell(rows[line], 3).value == items[line].statement, line
        for c, year in enumerate(years, start=first):
            got, want = ws.cell(rows[line], c).value, history.value(line, year)
            if want is None:
                assert got is None, (line, year)
            else:
                assert got == pytest.approx(want, rel=1e-15, abs=0.0), (line, year)  # 16 digits kept (L61)
                values += 1
    assert values == len(history.values)
    assert not any(isinstance(c.value, str) and c.value.startswith("=") for row in ws.iter_rows() for c in row)
    assert ws.protection.sheet  # cited facts, not assumptions (L62)
    return values


def check_base_column(built, wb, history, model) -> int:
    """Each base-year input is a link to its History cell, in the manifest, with the history's value (the engine's
    opening balance sheet), or an explicit zero for an optional line the history lacks (Codex U3, U6); the number
    of links."""
    base, ev = model.base_year, Evaluator(wb)
    listed = {(m.sheet, m.cell): m.line for m in built.manifest if m.fiscal_year == base}
    inputs = [("BS", line, line, line in engine.OPTIONAL_BS) for line in engine.ASSETS + engine.CLAIMS]
    inputs += [("BS", f"reported:{line}", line, False) for line in ("total_assets", "total_liabilities_and_equity")]
    inputs += [("IS", "revenue", "revenue", False), ("CF", "dividends", "dividends", True)]
    links = 0
    for sheet, key, line, optional in inputs:
        cell = f"C{sheet_rows(wb, sheet)[key]}"
        held = history.value(line, base)
        if held is None:
            assert optional and wb[sheet][cell].value == 0.0 and (sheet, cell) not in listed, (sheet, key)
            held = 0.0
        else:
            assert wb[sheet][cell].value == f"=History!{history_cell(wb, line, base).coordinate}", (sheet, key)
            assert listed[(sheet, cell)] == key
            assert ev.value(sheet, cell) == pytest.approx(held, rel=1e-15, abs=0.0)
            links += 1
        if sheet == "BS" and key == line:
            assert float(model.balance_sheet.loc[line, base]) == pytest.approx(held, rel=1e-15, abs=0.0)
    return links


def tie_out(wb, history) -> int:
    """Each printed line of FY2022-FY2025 against its History cell, within half a thousand, from the golden file of
    the filing the sheet names for that statement-year (Codex U6); the number of lines compared."""
    checked = 0
    for year in (2022, 2023, 2024, 2025):
        for statement in ("IS", "BS", "CF"):
            accession = history_cell(wb, excel.ACCESSION + statement, year).value
            assert accession == history.accession[(statement, year)]
            with open(fx.GOLDEN / fx.GOLDEN_FILE[accession], newline="") as fh:
                rows = [r for r in csv.DictReader(fh) if r["statement"] == statement and int(r["fiscal_year"]) == year]
            for r in rows:
                got = history_cell(wb, r["line_item"], year).value
                assert got == pytest.approx(int(r["value_thousands"]) / 1000, abs=0.0005), (statement, r, accession)
                checked += 1
    return checked


def test_the_history_sheet_holds_the_history_and_the_base_column_links_to_it(tmp_path):
    history, aset, debt = synthetic_history(), synthetic_set(), schedule(tranches=notes())
    built, wb = build(tmp_path, history, aset, debt)
    model = engine.project(history, aset, debt)
    assert check_history_sheet(wb, history) == len(history.values) == 43
    assert check_base_column(built, wb, history, model) == len(engine.ASSETS + engine.CLAIMS) + 4
    assert wb.sheetnames[:2] == ["Inputs", "History"]


def test_an_optional_line_the_history_lacks_is_an_explicit_zero(tmp_path):
    # Deferred tax assets folded into other non-current assets (the balance sheet still foots), no dividends.
    full = synthetic_history()
    values = {k: v for k, v in full.values.items() if k not in {("deferred_tax_assets", 2024), ("dividends", 2024)}}
    values[("other_noncurrent_assets", 2024)] = 40.0
    history, aset, debt = replace(full, values=values), synthetic_set(), schedule(tranches=notes())
    built, wb = build(tmp_path, history, aset, debt)
    model = engine.project(history, aset, debt)
    check_history_sheet(wb, history)
    assert check_base_column(built, wb, history, model) == len(engine.ASSETS + engine.CLAIMS) + 2
    reconcile_all(built, wb, model, debt)


def test_the_history_sheet_ties_out_to_the_printed_10ks_of_the_filings_it_names(tmp_path, model_nov):  # noqa: F811
    # Codex U6: each statement-year's filing, read from the History sheet, picks the golden file it is compared with.
    history, aset, debt, model, auth = model_nov
    built, wb = build(tmp_path, history, aset, debt, authorization=auth)
    assert check_history_sheet(wb, history) == len(history.values)
    assert tie_out(wb, history) == 208  # every printed line of those 12 statement-years (the golden scope is locked)
    # The FY2025 base column: links to those cells, with the engine's opening balance sheet (Codex U6).
    assert model.base_year == 2025
    assert check_base_column(built, wb, history, model) >= len(engine.ASSETS + engine.CLAIMS) - len(engine.OPTIONAL_BS)
    reconcile_all(built, wb, model, debt)


def test_an_unknown_line_in_the_history_gets_no_workbook(tmp_path):
    history = synthetic_history()
    odd = replace(history, values=history.values | {("not_a_line", 2024): 1.0})
    with pytest.raises(ValueError, match="outside the standardized catalog"):
        excel.history_rows(odd)
