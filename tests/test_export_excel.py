"""The model workbook, slices 5a to 5c and 6a (D-045 to D-048, D-050): live formulas for the whole projection and
the repurchase bridge, recomputed here by a test-only evaluator of the restricted subset (not E4: increment 6b
recalculates with LibreOffice). The History sheet and the input perturbation are in tests/reconciliation.

The reconciliation helpers read values through `reader` (anything with `value(sheet, cell)`): the evaluator by
default, or a LibreOffice-recalculated copy's cached values (tests/reconciliation/lo_harness.py, D-052)."""

import math
from collections import Counter
from dataclasses import replace
from datetime import date

import pandas as pd
import pytest
from excel_eval import Evaluator, functions_used, parse, serial
from model_support import CIK, assumption_set, schedule, short_term, synthetic_history
from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.utils.cell import range_boundaries
from test_model_hsy import DRAFTS, hsy, model_nov  # noqa: F401  (fixtures)

from aegis.export import excel
from aegis.model import assumptions as asm
from aegis.model import authorization, engine
from aegis.model.assumptions import KEYS
from aegis.model.schedules import Tranche

TABLES = {"IS": "income_statement", "BS": "balance_sheet", "CF": "cash_flow", "Valve": "valve"}
TIERS = set(engine.TIER_IDS.values())  # the short-term tiers' rows in the debt table
EXCEL_ABS, EXCEL_REL = 1e-6, 1e-12  # VALIDATION §3: Excel vs Python, currency lines
COUNT_LINES = set(excel.COUNTS)  # the totals of the Checks sheet
# The engine's debt-table columns for each tier, by Valve row (None: always zero for that tier).
TIER_ROWS = {
    "revolver": {"opening": "revolver_opening", "issued": "draw", "repaid": "revolver:paid",
                 "closing": "revolver_closing", "interest": "revolver:interest"},
    "commercial_paper": {"opening": "cp_opening", "issued": None, "repaid": "commercial_paper:due",
                         "closing": "cp_closing", "interest": "commercial_paper:interest"},
    "bank_borrowings": {"opening": "bank_opening", "issued": None, "repaid": "bank_due", "closing": "bank_closing",
                        "interest": "bank_borrowings:interest"},
}  # fmt: skip
TIER_RATES = {"revolver": "valve_rate", "commercial_paper": "cp_rate", "bank_borrowings": "bank_rate"}

SYNTHETIC = {
    "revenue_growth": [0.05, -0.02, 0.10, 0.0, 0.03],
    "gross_margin": [0.40, 0.38, 0.42, 0.41, 0.39],
    "restructuring": [-3.0, 0.0, -1.5, 0.0, -0.5],
    "impairment_goodwill": [0.0, 2.0, 0.0, 0.0, 1.0],
    "impairment_intangibles": [1.0, 0.0, 0.5, 0.0, 0.0],
    "impairment_ppe": [0.0, 0.0, 0.0, 3.0, 0.0],
    "other_operating": [0.7, -0.2, 0.0, 0.1, 0.0],
    "dso_days": [30.0, 32.0, 31.0, 29.0, 30.0],
    "dividend_growth": [0.1, 0.0, -0.05, 0.02, 0.0],
}
# Codex R5: two sets that reach every branch of the year-end step between them. A: three tiers, the revolver
# maturing mid-2027 with paper partly rolled and half its draws refinanced into a note that is re-issued twice;
# a draw capped by the commitment, cash between zero and the minimum, funding gaps, and loss years with and
# without a tax benefit. C: a draw, partial and full repayments, then surplus cash kept.
VALVE_A = {
    "buybacks_program": [150.0, 0.0, 0.0, 300.0, 0.0],
    "bank_rollover_share": 0.6,
    "cp_rollover_after_expiry": 0.5,
    "revolver_refinance_share": [0.0, 0.0, 0.5, 0.0, 0.0],
    "refinance_tenor_years": 1.0,
    "refinance_share": [0.5, 0.5, 0.5, 0.8, 0.5],
    "restructuring": [0.0, 0.0, 0.0, -400.0, -300.0],
    "loss_tax_benefit_rate": [0.0, 0.0, 0.0, 0.0, 0.2],
}
VALVE_C = {"buybacks_program": [150.0, 0.0, 0.0, 0.0, 0.0]}
# Codex S6: a synthetic bridge whose mechanical set reaches every path of the plan: floors binding (2025), a
# program approved after a disclosure's date in its year (2026-02, not eligible for 2026's disclosure), an
# assumed authorization of $1 (2026: added, but no program), the cap cutting (2026, 2028), and a cited program
# counting from 2028 used before the assumed one of 2027. EXPLICIT is a set the engine accepts without the cap.
QA, QB = "0000000999-25-000202", "0000000999-26-000303"
NEW = [0.0, authorization.TOL, 80.0, 0.0, 500.0]
MECHANICAL = {"buybacks_program": [100.0, 300.0, 50.0, 400.0, 100.0], "buybacks_offset": [10.0, 15.0, 15.0, 15.0, 15.0],
              "buyback_new_authorization": NEW}  # fmt: skip
EXPLICIT = {"buybacks_program": [120.0, 200.0, 50.0, 150.0, 100.0], "buybacks_offset": [20.0, 15.0, 15.0, 15.0, 15.0],
            "buyback_new_authorization": NEW}  # fmt: skip


def synthetic_set(**changes):
    """Five years with every operating driver moving and every charge taken."""
    return assumption_set(horizon=5, **(SYNTHETIC | changes))


def valve_a(**changes):
    """History, set and schedule of case A (short-term debt 75: revolver 20, paper 30, bank 25)."""
    debt = schedule(capacity=150.0, valve=20.0, cp=30.0, bank=25.0, expiry=date(2027, 6, 30))
    return synthetic_history(short_term(75.0)), assumption_set(horizon=5, **(VALVE_A | changes)), debt


def valve_c():
    return synthetic_history(), assumption_set(horizon=5, **VALVE_C), schedule(capacity=300.0)


def bridge_auth(program_2025: float = 120.0, approved_2026: date = date(2026, 2, 15)):
    """Two programs remaining at the base date (2024-12-31), two approved later, and disclosures in 2025 and 2026."""
    late = authorization.Program("2026-02", 200.0, 0.0, approved_2026, 2 if approved_2026.year == 2026 else 1, QB)
    programs = (authorization.Program("2023-01", 100.0, 0.25, None, 1, QA),
                authorization.Program("2024-06", 50.0, 0.0, None, 1, QA), late,
                authorization.Program("2028-09", 150.0, 0.0, date(2028, 9, 30), 4, QB))  # fmt: skip
    known = (authorization.Known(1, program_2025, 20.0, date(2025, 6, 30), 0.5, QA),
             authorization.Known(2, 25.0, 10.0, date(2026, 1, 31), 0.0, QB))  # fmt: skip
    return authorization.Authorization(CIK, date(2024, 12, 31), "10-K", programs, known, {}, {}, {}, "", pd.DataFrame())


def bridge_set(mechanical: bool = True, **changes):
    items = {k: {"values": v, "basis": "judgment:test"} for k, v in ((MECHANICAL if mechanical else EXPLICIT)
                                                                     | changes).items()}  # fmt: skip
    aset = assumption_set(horizon=5, **{k: v["values"] for k, v in items.items()})
    if not mechanical:
        return aset
    items = {a.key: {"values": list(a.values), "basis": a.basis} for a in aset.assumptions}
    return asm.build(cik=CIK, scenario="mechanical", as_of=aset.as_of, horizon_years=5, items=items)


def edit_set(aset, key: str, t: int, value: float):
    """The set with one value changed, its scenario kept (an edit made in the workbook)."""
    items = tuple(replace(a, values=tuple(value if i == t else v for i, v in enumerate(a.values, start=1)))
                  if a.key == key else a for a in aset.assumptions)  # fmt: skip
    return replace(aset, assumptions=items)


def notes():
    return (Tranche("t1", 100.0, 0.05, date(2025, 7, 2)), Tranche("t2", 300.0, 0.04, date(2030, 6, 30)))


def build(tmp_path, history, aset, debt, authorization=None):
    built = excel.build_workbook(history, aset, debt, tmp_path / "model.xlsx", authorization=authorization)
    return built, load_workbook(built.path)  # formulas, not cached values


def close(got: float, want: float) -> bool:
    return abs(got - want) <= EXCEL_ABS + EXCEL_REL * max(abs(got), abs(want))


def residuals(built, wb, model, reader=None) -> dict[tuple[str, str, int], float]:
    """Each statement and valve formula recomputed from the workbook against the engine, within VALIDATION §3."""
    ev = reader or Evaluator(wb)
    out = {}
    for m in built.manifest:
        table = getattr(model, TABLES[m.sheet]) if m.sheet in TABLES else None
        if table is None or m.line not in table.index or m.fiscal_year not in table.columns:
            continue  # the Valve sheet's workings are compared through these; IS and CF have no base year
        expected = float(table.loc[m.line, m.fiscal_year])
        got = ev.value(m.sheet, m.cell)
        assert close(got, expected), (m, got, expected)
        out[(m.sheet, m.line, m.fiscal_year)] = abs(got - expected)
    return out


def flags(built, wb, reader=None) -> dict[tuple[str, int | None], float]:
    """Every check cell's value, by check and year; the counts (year None) are those the Inputs sheet shows."""
    ev = reader or Evaluator(wb)
    out = {(m.line, m.fiscal_year): ev.value(m.sheet, m.cell) for m in built.manifest if m.sheet == "Checks"}
    shown = {m.line: ev.value(m.sheet, m.cell) for m in built.manifest if m.sheet == "Inputs"}
    assert shown == {key: out[(key, None)] for key in excel.COUNTS}
    assert out[("flags", None)] == out[("invalid_inputs", None)] + out[("integrity_failures", None)]
    return out


def raised(built, wb) -> set[tuple[str, int | None]]:
    return {k for k, v in flags(built, wb).items() if v and k[0] not in COUNT_LINES}


def counts(built, wb) -> dict[str, float]:
    found = flags(built, wb)
    return {key: found[(key, None)] for key in excel.COUNTS}


def input_cell(wb, key: str, year: int):
    ws = wb["Inputs"]
    head = next(r for r in range(1, 40) if ws.cell(r, 1).value == "assumption")
    row = next(r for r in range(head, head + 60) if ws.cell(r, 1).value == key)
    col = next(c for c in range(1, 20) if ws.cell(head, c).value == year)
    return ws.cell(row, col)


def sheet_rows(wb, sheet: str) -> dict[str, int]:
    ws = wb[sheet]
    return {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value}


def history_cell(wb, line: str, year: int):
    """A value's cell on the History sheet (Codex U2), by its line item and fiscal year."""
    ws = wb["History"]
    row = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == line)
    col = next(c for c in range(excel.HISTORY_FIRST_YEAR_COLUMN, ws.max_column + 1) if ws.cell(2, c).value == year)
    return ws.cell(row, col)


def year_columns(model) -> dict[int, str]:
    return {y: get_column_letter(excel.FIRST_YEAR_COLUMN + i) for i, y in enumerate((model.base_year, *model.years))}


def reconcile_notes(wb, model, base_date, reader=None) -> int:
    """Each link and year against the engine's debt table (Codex Q5, R5): which notes exist, their maturity dates
    and whether each is current, exactly; their amounts within VALIDATION §3. The number of rows compared."""
    ev, rows, cols = reader or Evaluator(wb), sheet_rows(wb, "Debt"), year_columns(model)
    lids = [key[: -len(":maturity")] for key in rows if key.endswith(":maturity")]
    table = model.debt[~model.debt.instrument_id.isin(TIERS)]
    compared = 0
    for t, year in enumerate(model.years, start=1):

        def v(lid: str, name: str, col: str = cols[year]) -> float:
            key = f"{lid}:{name}"
            return ev.value("Debt", f"{col}{rows[key]}") if key in rows else 0.0

        def opening(lid: str, col: str = cols[year]) -> float:
            if f"{lid}:opening" in rows:  # the revolver's chain carries its amounts from year to year
                return v(lid, "opening", col)
            return v(lid, "start", col) * ev.value("Debt", f"C{rows[lid + ':principal']}")

        expected = {r.instrument_id: r for r in table[table.fiscal_year == year].itertuples()}
        present = {lid for lid in lids if opening(lid) > 0 or v(lid, "issued") > 0}
        assert present == set(expected), (year, sorted(present ^ set(expected)))
        next_end = engine.add_years(base_date, t + 1)
        for lid in present:
            e = expected[lid]
            maturity = pd.Timestamp(e.maturity).date()
            assert ev.value("Debt", f"C{rows[lid + ':maturity']}") == serial(maturity), (lid, year)
            got = {"opening": opening(lid), "issued": v(lid, "issued"), "repaid": v(lid, "repaid"),
                   "closing": v(lid, "closing"), "interest": v(lid, "interest")}  # fmt: skip
            for name, value in got.items():
                assert close(value, float(getattr(e, name))), (lid, year, name)
            assert (v(lid, "current") > 0) == (e.closing > 0 and maturity <= next_end), (lid, year)
            compared += 1
    return compared


def reconcile_tiers(wb, model, debt, reader=None) -> int:
    """Each short-term tier's row of the debt table (Codex R5): amounts within VALIDATION §3, its rate and the
    revolver's maturity exactly."""
    ev, rows, cols = reader or Evaluator(wb), sheet_rows(wb, "Valve"), year_columns(model)
    expiry = sheet_rows(wb, "Debt")["revolver_maturity"]
    compared = 0
    for e in model.debt[model.debt.instrument_id.isin(TIERS)].itertuples():
        col = cols[e.fiscal_year]
        for name, line in TIER_ROWS[e.instrument_id].items():
            got = 0.0 if line is None else ev.value("Valve", f"{col}{rows[line]}")
            assert close(got, float(getattr(e, name))), (e.instrument_id, e.fiscal_year, name, got)
        rate = input_cell(wb, TIER_RATES[e.instrument_id], e.fiscal_year).value
        assert rate == pytest.approx(e.coupon, rel=1e-15, abs=0.0)  # 16 digits kept (L61)
        if e.instrument_id == "revolver" and debt.expiry is not None:
            assert ev.value("Debt", f"C{expiry}") == serial(debt.expiry) == serial(pd.Timestamp(e.maturity).date())
        else:
            assert e.maturity is None or pd.isna(e.maturity)
        compared += 1
    assert compared == len(TIERS) * len(model.years)
    return compared


def reconcile_all(built, wb, model, debt, reader=None) -> None:
    """Every statement line, valve line and debt-table row against the engine (Codex R5), and the base column's
    links to the History sheet against the engine's opening balance sheet (Codex U6)."""
    h = len(model.years)
    found = residuals(built, wb, model, reader)
    linked = {m.line for m in built.manifest if (m.sheet, m.fiscal_year) == ("BS", model.base_year)}
    linked &= set(engine.ASSETS + engine.CLAIMS)
    assert Counter(sheet for sheet, _, _ in found) == {
        "IS": len(engine.IS_LINES) * h, "BS": len(engine.BS_LINES) * h + len(excel.TOTALS) + len(linked),
        "CF": len(engine.CF_LINES) * h, "Valve": len(engine.VALVE_LINES) * h}  # fmt: skip
    assert reconcile_notes(wb, model, debt.base_date, reader) == len(model.debt[~model.debt.instrument_id.isin(TIERS)])
    reconcile_tiers(wb, model, debt, reader)


def reconcile_bridge(wb, model, auth, reader=None) -> int:
    """Every plan line and program balance against the engine's plan within VALIDATION §3, and which programs open,
    count and may cover the disclosed repurchases exactly, recomputed here from the bridge (Codex S6)."""
    ev, rows, cols = reader or Evaluator(wb), sheet_rows(wb, "Bridge"), year_columns(model)

    def cell(key: str, year: int) -> float:
        return ev.value("Bridge", f"{cols[year]}{rows[key]}")

    plan, compared = model.buybacks, 0
    for line in plan.index:
        for year in model.years:
            want = float(plan.loc[line, year])
            if math.isnan(want):  # the engine's plan has no balance before a program counts
                assert cell(line, year) == 0.0 and cell("counted:" + line.removeprefix(authorization.REMAINING),
                                                        year) == 0.0, (line, year)  # fmt: skip
            else:
                assert close(cell(line, year), want), (line, year, cell(line, year), want)
            compared += 1
    for t, year in enumerate(model.years, start=1):
        known = auth.known_in(t)
        for prog in auth.programs:
            approved = prog.approved is None or (known is not None and prog.approved <= known.through)
            eligible = known is not None and known.program > authorization.TOL and prog.year <= t and approved
            status = tuple(cell(f"{kind}:{prog.name}", year) for kind in ("opens", "counted", "eligible"))
            assert status == (prog.year == t, prog.year <= t, eligible), (prog, year)
        for s, own in enumerate(model.years, start=1):  # an assumed program counts from its year if above $1
            name, new = f"assumed FY{auth.base_date.year + s}", model.buybacks.loc["authorization_added", own]
            counting = s <= t and authorization.REMAINING + name in plan.index
            assert cell(f"counted:{name}", year) == counting, (name, year, new)
            if authorization.REMAINING + name not in plan.index:
                assert cell(authorization.REMAINING + name, year) == 0.0
    assert ev.value("Bridge", f"{cols[model.base_year]}{rows['mechanical']}") in (0.0, 1.0)
    return compared


def precedents(node, sheet: str):
    """Every cell a parsed formula refers to, in all branches (Excel's dependency graph, not one evaluation)."""
    if node[0] == "ref":
        target = node[1] or sheet
        lo_col, lo_row, hi_col, hi_row = range_boundaries(node[2])
        yield from ((target, f"{get_column_letter(c)}{r}") for r in range(lo_row, hi_row + 1)
                    for c in range(lo_col, hi_col + 1))  # fmt: skip
    for child in node[1:]:
        for item in child if isinstance(child, list) else [child]:
            if isinstance(item, tuple):
                yield from precedents(item, sheet)


def circular(wb, manifest) -> list[tuple[str, str]]:
    """A cycle among the formulas (D-006: the model has none), or an empty list."""
    graph = {(m.sheet, m.cell): set(precedents(parse(wb[m.sheet][m.cell].value), m.sheet)) for m in manifest}
    state: dict[tuple[str, str], int] = {}  # 1: on the current path, 2: done
    for root in graph:
        stack = [(root, iter(graph[root]))]
        state.setdefault(root, 1)
        if state[root] == 2:
            continue
        while stack:
            node, children = stack[-1]
            child = next((c for c in children if c in graph and state.get(c) != 2), None)
            if child is None:
                state[node] = 2
                stack.pop()
            elif state.get(child) == 1:
                return [n for n, _ in stack] + [child]
            else:
                state[child] = 1
                stack.append((child, iter(graph[child])))
    return []


def rich_notes():
    """Notes at both ends of the first year, on later year ends, on 29 February, and beyond the horizon."""
    return (
        Tranche("a", 100.0, 0.05, date(2025, 7, 2)),  # mid-year
        Tranche("b", 80.0, 0.04, date(2025, 12, 31)),  # on the first year end: its re-issue accrues nothing
        Tranche("c", 60.0, 0.03, date(2026, 12, 31)),  # on the next year end: current at the first
        Tranche("d", 50.0, 0.06, date(2024, 12, 31)),  # on the base date: matures in the first year
        Tranche("e", 40.0, 0.045, date(2028, 2, 29)),  # 29 February
        Tranche("g", 70.0, 0.035, date(2031, 6, 30)),  # beyond the horizon
    )


def debt_set(**changes):
    return synthetic_set(**({"refinance_share": [0.5, 1.0, 0.0, 0.8, 1.0], "refinance_coupon": [0.06, 0.065, 0.07,
                            0.05, 0.055], "refinance_tenor_years": [1.0, 2.0, 1.0, 1.0, 1.0]} | changes))  # fmt: skip


def branches(model, debt) -> set[str]:
    """The branches of the year-end step and the debt rules a projection goes through (Codex R5)."""
    found = set()
    ids = set(model.debt.instrument_id)
    for y in model.years:
        v, cash = model.valve[y], model.balance_sheet.loc["cash", y]
        mid = v.revolver_closing - v.draw + v.repay_revolver  # the draws before the step
        tests = {
            "draw": 0 < v.draw < v.available - 1e-9,
            "draw capped by the commitment": v.draw > 0 and abs(v.draw - v.available) <= 1e-9,
            "no capacity left": v.cash_before_valve < v.min_cash and v.available == 0,
            "partial repayment": 0 < v.repay_revolver < mid - 1e-9,
            "full repayment": v.repay_revolver > 0 and abs(v.repay_revolver - mid) <= 1e-9,
            "surplus kept": v.cash_before_valve > v.min_cash and mid == 0,
            "cash between zero and the minimum": 0 < cash < v.min_cash - 1e-6,
            "funding gap": v.funding_gap > 0 and v.min_cash_shortfall > v.funding_gap,
            "debt service shortfall": v.debt_service_shortfall > 0,
            "paper partly rolled at the maturity": v.due_at_expiry > 0 and 0 < v.cp_closing < v.cp_opening,
            "bank borrowings partly rolled": 0 < v.bank_due < v.bank_opening,
            "loss without a tax benefit": model.income_statement.loc["pretax_income", y] < 0
            and model.income_statement.loc["income_tax", y] == 0,
            "loss with a tax benefit": model.income_statement.loc["pretax_income", y] < 0
            and model.income_statement.loc["income_tax", y] > 0,
        }
        found |= {name for name, hit in tests.items() if hit}
    if debt.expiry is not None and debt.expiry != engine.add_years(
        debt.base_date, debt.expiry.year - debt.base_date.year
    ):
        found.add("revolver maturing mid-year")
    found |= {"revolver draws refinanced into a note"} if "revolver/refi" in ids else set()
    found |= {"the refinancing note re-issued"} if "revolver/refi/refi" in ids else set()
    return found


def test_the_formulas_reproduce_the_engine_on_every_line(tmp_path):
    history, aset, debt = synthetic_history(), synthetic_set(), schedule(tranches=notes())
    built, wb = build(tmp_path, history, aset, debt)
    model = engine.project(history, aset, debt)
    assert built.input_hash == model.input_hash
    # Written from METHODOLOGY, not from the engine's code, so the agreement is VALIDATION §3's, not bitwise.
    reconcile_all(built, wb, model, debt)
    assert set(flags(built, wb).values()) == {0.0}


def test_hersheys_mechanical_run_with_its_bridge(tmp_path, model_nov):  # noqa: F811
    history, aset, debt, model, auth = model_nov
    built, wb = build(tmp_path, history, aset, debt, authorization=auth)
    assert built.input_hash == model.input_hash
    reconcile_all(built, wb, model, debt)  # openpyxl keeps 16 digits of each input (L61)
    assert wb["Inputs"]["B5"].value == aset.set_id and wb["Inputs"]["B6"].value == "draft"
    assert set(flags(built, wb).values()) == {0.0}
    # Codex S1-S6: the bridge is live formulas, reconciled line by line; its cited facts are protected inputs.
    assert reconcile_bridge(wb, model, auth) == len(model.buybacks.index) * len(model.years)
    ws, rows = wb["Bridge"], sheet_rows(wb, "Bridge")
    assert ws.protection.sheet and ws.cell(rows["fingerprint"], 2).value == auth.fingerprint()
    assert ws.cell(rows["mechanical"], 3).value == 1
    assert not any(isinstance(c.value, str) and "frozen" in c.value for row in wb["Inputs"].iter_rows() for c in row)
    # An edit to a repurchase assumption moves the plan, cash and debt as a fresh engine run does (Codex S1).
    year = model.years[1]
    cell = input_cell(wb, "buybacks_program", year)
    cell.value = cell.value + 1000.0
    edited = engine.project(history, edit_set(aset, "buybacks_program", 2, cell.value), debt, authorization=auth)
    assert edited.buybacks.loc["program_cut", year] > 0.0  # mechanical: the cap cuts the extra purchases
    reconcile_all(built, wb, edited, debt)
    reconcile_bridge(wb, edited, auth)
    assert set(flags(built, wb).values()) == {0.0}


@pytest.mark.parametrize("scenario", ["base", "bear", "bull"])
def test_hersheys_h5_sets_with_their_bridge(tmp_path, model_nov, scenario):  # noqa: F811
    # G2 criterion 2 without LibreOffice (Codex AA3, D-060): each set Guohuan made in H5 (D-059), built as a workbook
    # and recomputed by the test-only evaluator, against the engine on every statement, valve, debt-table and bridge
    # line; the set's id and status (approved base, draft bear and bull) are carried into the Inputs sheet.
    history, _, debt, _, auth = model_nov
    aset = asm.load_toml(DRAFTS / f"hsy_{scenario}.toml")
    model = engine.project(history, aset, debt, authorization=auth)
    built, wb = build(tmp_path, history, aset, debt, authorization=auth)
    assert built.input_hash == model.input_hash
    reconcile_all(built, wb, model, debt)
    assert reconcile_bridge(wb, model, auth) == len(model.buybacks.index) * len(model.years)
    assert set(flags(built, wb).values()) == {0.0}
    status = "approved" if scenario == "base" else "draft"
    assert (wb["Inputs"]["B5"].value, wb["Inputs"]["B6"].value) == (aset.set_id, status)


def test_every_manifest_cell_holds_a_formula_in_the_restricted_subset(tmp_path):
    built, wb = build(tmp_path, *valve_a())
    listed = {(m.sheet, m.cell) for m in built.manifest}
    for sheet, cell in listed:
        formula = wb[sheet][cell].value
        assert isinstance(formula, str) and formula.startswith("="), (sheet, cell, formula)
        assert functions_used(formula) <= excel.FUNCTIONS
        parse(formula)
    # Every forecast cell of the statements, the valve and the checks is listed, and nothing else is a formula.
    formulas = {(ws.title, c.coordinate) for ws in wb for row in ws.iter_rows() for c in row
                if isinstance(c.value, str) and c.value.startswith("=")}  # fmt: skip
    assert formulas == listed
    manifest = [tuple(r) for r in wb["Manifest"].iter_rows(min_row=2, values_only=True)]
    assert manifest == [(m.sheet, m.cell, m.line, m.fiscal_year) for m in built.manifest]
    assert wb.calculation.fullCalcOnLoad  # no cached values: recalculate on open


def test_no_formula_depends_on_itself(tmp_path, model_nov):  # noqa: F811
    # D-006: no circularity, in every branch of every IF (the evaluator follows only the branch taken). The
    # revolver's chain depends on cash, so a total over the years (as for notes) would make one (REFINANCING).
    history, aset, debt, _, auth = model_nov
    cases = {"a": valve_a(), "hsy": (history, aset, debt), "notes": (synthetic_history(), debt_set(),
             schedule(tranches=rich_notes(), expiry=date(2026, 12, 31))),
             "bridge": (synthetic_history(), bridge_set(), schedule(tranches=notes()))}  # fmt: skip
    bridges = {"hsy": auth, "bridge": bridge_auth()}
    for name, case in cases.items():
        built, wb = build(tmp_path / name, *case, authorization=bridges.get(name))
        assert circular(wb, built.manifest) == [], name
    wb["Valve"]["D2"].value = "=Valve!E2"  # a cycle planted through a later year is found
    assert circular(wb, built.manifest)


def test_every_line_and_input_has_a_readable_label(tmp_path):
    history, aset = synthetic_history(), synthetic_set()
    _, wb = build(tmp_path, history, aset, schedule(tranches=notes()))
    for sheet, lines in (("IS", engine.IS_LINES), ("BS", engine.BS_LINES), ("CF", engine.CF_LINES),
                         ("Valve", engine.VALVE_LINES)):  # fmt: skip
        ws = wb[sheet]
        assert [ws.cell(r, 1).value for r in range(2, 2 + len(lines))] == list(lines)  # the reconciliation keys
        for r in range(2, 2 + len(lines)):
            assert isinstance(ws.cell(r, 2).value, str) and ws.cell(r, 2).value.strip(), (sheet, r)
    assert all("$ millions" in wb[sheet]["B1"].value for sheet in ("IS", "BS", "CF", "Valve"))
    assert wb["IS"]["B3"].value == "Cost of goods sold"
    for item in aset.assumptions:
        spec = KEYS[item.key]
        label = input_cell(wb, item.key, 2025).offset(column=-2).value  # column B, beside the first year (D)
        assert label.startswith(spec.description) and excel.UNITS[spec.unit] in label, (item.key, label)
    assert excel.driver_label("revenue_growth") == "Revenue growth over the prior year [ratio]"
    assert excel.driver_label("amortization") == "Amortization of intangibles ($m)"


def test_the_formulas_are_live(tmp_path):
    # One more point of growth in the first year moves that year's revenue by exactly 1% of the base year's,
    # and every later revenue by the same ratio (hand-derived), without rebuilding.
    history, aset, debt = synthetic_history(), synthetic_set(), schedule(tranches=notes())
    built, wb = build(tmp_path, history, aset, debt)
    cell = {(m.sheet, m.line, m.fiscal_year): m.cell for m in built.manifest}
    ev = Evaluator(wb)
    before = {(s, c): ev.value(s, c) for (s, _, _), c in cell.items()}  # cells repeat across sheets
    input_cell(wb, "revenue_growth", 2025).value = 0.06  # FY2025 growth: 5% -> 6%
    after = Evaluator(wb)
    base_revenue = history.require("revenue", 2024)
    first = cell[("IS", "revenue", 2025)]
    assert after.value("IS", first) - before[("IS", first)] == pytest.approx(0.01 * base_revenue, abs=1e-12)
    for year in range(2026, 2030):
        c = cell[("IS", "revenue", year)]
        assert after.value("IS", c) / before[("IS", c)] == pytest.approx(1.06 / 1.05, rel=1e-14)
    receivables = cell[("BS", "accounts_receivable", 2025)]
    assert after.value("BS", receivables) == pytest.approx(before[("BS", receivables)] * 1.06 / 1.05, rel=1e-14)


def test_every_branch_of_the_year_end_step_reconciles(tmp_path):
    # Codex R5: between them, cases A and C reach every branch; each reconciles line by line and link by link.
    reached = set()
    for name, (history, aset, debt) in {"a": valve_a(), "c": valve_c()}.items():
        built, wb = build(tmp_path / name, history, aset, debt)
        model = engine.project(history, aset, debt)
        reconcile_all(built, wb, model, debt)
        assert set(flags(built, wb).values()) == {0.0}
        reached |= branches(model, debt)
    assert reached == {"draw", "draw capped by the commitment", "no capacity left", "partial repayment",
                       "full repayment", "surplus kept", "cash between zero and the minimum", "funding gap",
                       "debt service shortfall", "paper partly rolled at the maturity", "bank borrowings partly rolled",
                       "loss without a tax benefit", "loss with a tax benefit", "revolver maturing mid-year",
                       "revolver draws refinanced into a note", "the refinancing note re-issued"}  # fmt: skip
    # Codex R1: the refinancing note (half the 120 drawn when the revolver matures on 2027-06-30) accrues from
    # that date, matures a year later and is re-issued at 80%, then at 50%.
    history, aset, debt = valve_a()
    row = engine.project(history, aset, debt).debt.set_index(["instrument_id", "fiscal_year"])
    assert row.loc[("revolver/refi", 2027), "issued"] == pytest.approx(60.0, abs=0.05)
    assert pd.Timestamp(row.loc[("revolver/refi", 2027), "maturity"]).date() == date(2028, 6, 30)
    assert row.loc[("revolver/refi/refi", 2028), "issued"] == pytest.approx(0.8 * row.loc[("revolver/refi", 2027),
                                                                                           "issued"])  # fmt: skip
    assert ("revolver/refi/refi/refi", 2029) in row.index


@pytest.mark.parametrize("key, year, value", [
    ("min_cash", 2026, 20.0), ("tax_rate", 2025, 0.30), ("valve_rate", 2027, 0.09), ("revenue_growth", 2026, 0.15),
    ("refinance_share", 2028, 0.0), ("revolver_refinance_share", 2027, 1.0), ("loss_tax_benefit_rate", 2028, 0.15),
    ("cp_rollover_after_expiry", 2027, 1.0)])  # fmt: skip
def test_an_edit_matches_a_fresh_engine_run_without_a_rebuild(tmp_path, key, year, value):
    # Codex R6: the edited workbook equals the engine's run of the edited set on every line, link and tier.
    history, aset, debt = valve_a()
    built, wb = build(tmp_path, history, aset, debt)
    values = [aset.value(key, t) for t in range(1, 6)]
    values[year - 2025] = value
    edited = valve_a(**{key: values})[1]
    model = engine.project(history, edited, debt)
    before = engine.project(history, aset, debt)
    moved = max((getattr(model, t) - getattr(before, t)).abs().to_numpy().max() for t in ("valve", "balance_sheet"))
    assert moved > 1e-3  # the edit changes the projection
    input_cell(wb, key, year).value = value
    reconcile_all(built, wb, model, debt)
    assert set(flags(built, wb).values()) == {0.0}


def test_an_edit_the_engine_would_refuse_raises_a_flag(tmp_path):
    history, debt = synthetic_history(), schedule(tranches=notes())
    built, wb = build(tmp_path, history, synthetic_set(), debt)
    assert set(flags(built, wb).values()) == {0.0}

    # A goodwill charge above the remaining balance: flagged in that year and every later one, as the
    # engine refuses the same values.
    charge = history.value("goodwill", 2024, 0.0) + 10.0
    input_cell(wb, "impairment_goodwill", 2026).value = charge
    assert raised(built, wb) == {("floor:goodwill", y) for y in range(2026, 2030)}
    assert counts(built, wb) == {"flags": 4.0, "invalid_inputs": 4.0, "integrity_failures": 0.0}
    with pytest.raises(ValueError, match="the set drives goodwill"):
        engine.project(history, synthetic_set(impairment_goodwill=[0.0, charge, 0.0, 0.0, 1.0]), debt)
    input_cell(wb, "impairment_goodwill", 2026).value = 2.0

    # A driver outside its bounds: flagged in its year only; the bound itself is allowed, as in the set.
    days = [30.0, 32.0, 366.0, 29.0, 30.0]
    input_cell(wb, "dso_days", 2027).value = 366.0
    assert raised(built, wb) == {("bounds:dso_days", 2027)}
    with pytest.raises(ValueError, match="outside"):
        synthetic_set(dso_days=days)
    input_cell(wb, "dso_days", 2027).value = 365.0
    assert set(flags(built, wb).values()) == {0.0}
    engine.project(history, synthetic_set(dso_days=[30.0, 32.0, 365.0, 29.0, 30.0]), debt)  # accepted
    input_cell(wb, "tax_rate", 2026).value = 0.7  # Codex R6: one invalid edit, and the flag it must raise
    assert raised(built, wb) == {("bounds:tax_rate", 2026)}
    assert counts(built, wb) == {"flags": 1.0, "invalid_inputs": 1.0, "integrity_failures": 0.0}
    input_cell(wb, "tax_rate", 2026).value = 0.25


def test_the_opening_checks_and_the_integrity_checks_raise_their_flags(tmp_path):
    # Codex R3: inputs the engine refuses and engine checks failing are counted apart.
    history, aset, debt = valve_a()
    built, wb = build(tmp_path, history, aset, debt)
    model = engine.project(history, aset, debt)
    found = flags(built, wb)
    assert {k for k in found if k[0].startswith("check:")} == {(f"check:{name}", y) for name in excel.INTEGRITY
                                                               for y in model.years}  # fmt: skip
    assert list(dict.fromkeys(model.checks.check)) == list(excel.INTEGRITY)  # the engine's 19 checks, in order
    assert set(model.checks.status) == {"pass"} and set(found.values()) == {0.0}
    # The opening balance sheet: cash 10 higher on the History sheet (the base column links to it) no longer
    # foots, as the engine refuses it; and the projection carries the difference, so the balance sheet fails to
    # balance each year.
    history_cell(wb, "cash", 2024).value = 110.0
    assert raised(built, wb) == ({("opening:assets_foot", 2024), ("opening:balance", 2024)}
                                 | {("check:bs_identity", y) for y in model.years})  # fmt: skip
    assert counts(built, wb) == {"flags": 7.0, "invalid_inputs": 2.0, "integrity_failures": 5.0}
    with pytest.raises(ValueError, match="components sum to"):
        engine.project(synthetic_history(short_term(75.0) | {"cash": 110.0}), aset, debt)
    history_cell(wb, "cash", 2024).value = 100.0
    # The debt schedule against the balance sheet: paper typed 5 higher, as the engine refuses it.
    valve = sheet_rows(wb, "Valve")
    wb["Valve"][f"C{valve['cp_closing']}"].value = 35.0
    assert raised(built, wb) >= {("opening:short_term_debt", 2024)}
    assert counts(built, wb)["invalid_inputs"] == 1.0
    with pytest.raises(ValueError, match="short-term debt"):
        engine.project(history, aset, schedule(capacity=150.0, valve=20.0, cp=35.0, bank=25.0,
                                               expiry=date(2027, 6, 30)))  # fmt: skip
    wb["Valve"][f"C{valve['cp_closing']}"].value = 30.0
    # A formula typed over with a number: the roll-forward that reads it fails, and no input is invalid.
    cash = next(m.cell for m in built.manifest if (m.sheet, m.line, m.fiscal_year) == ("BS", "cash", 2026))
    wb["BS"][cash].value = Evaluator(wb).value("BS", cash) + 5.0
    assert ("check:cash_rollforward", 2026) in raised(built, wb)
    assert counts(built, wb)["invalid_inputs"] == 0.0 and counts(built, wb)["integrity_failures"] > 0


def test_the_notes_reproduce_the_engine_link_by_link(tmp_path):
    history, aset, debt = synthetic_history(), debt_set(), schedule(tranches=rich_notes())
    built, wb = build(tmp_path, history, aset, debt)
    model = engine.project(history, aset, debt)
    reconcile_all(built, wb, model, debt)
    ids = set(model.debt.instrument_id)
    # Chains of several re-issues; a share of 0 ends a chain; a re-issue maturing on the year end it was
    # issued in matures the next year with no interest, as in the engine (d/refi: issued and due 2025-12-31).
    assert {"a/refi/refi/refi/refi", "d/refi/refi"} <= ids and "d/refi/refi/refi" not in ids
    row = model.debt.set_index(["instrument_id", "fiscal_year"])
    assert row.loc[("d", 2025), "interest"] == 0.0 and row.loc[("d/refi", 2026), "interest"] == 0.0
    assert row.loc[("b/refi", 2025), "interest"] == 0.0  # issued on the year end: nothing accrues that year
    # 29 February plus one year is 28 February (not 1 March, which DATE alone would give).
    assert pd.Timestamp(row.loc[("e/refi", 2028), "maturity"]).date() == date(2029, 2, 28)


@pytest.mark.parametrize("tenor, maturity", [(1.0, date(2029, 2, 28)), (4.0, date(2032, 2, 29))])
def test_29_february_re_issued_into_common_and_leap_years(tmp_path, tenor, maturity):
    history, debt = synthetic_history(), schedule(tranches=rich_notes())
    aset = debt_set(refinance_tenor_years=[1.0, 2.0, 1.0, tenor, 1.0])
    _, wb = build(tmp_path, history, aset, debt)
    model = engine.project(history, aset, debt)
    reconcile_notes(wb, model, date(2024, 12, 31))
    assert Evaluator(wb).value("Debt", f"C{sheet_rows(wb, 'Debt')['e/refi:maturity']}") == serial(maturity)


def test_a_tenor_edit_changes_the_re_issues_without_a_rebuild(tmp_path):
    # Codex P10: one year's tenor 2 -> 1 makes four links mature into a year that re-issues nothing, so their
    # chains stop. The edited workbook must equal the engine's run of the edited set.
    history, debt = synthetic_history(), schedule(tranches=rich_notes())
    built, wb = build(tmp_path, history, debt_set(), debt)
    input_cell(wb, "refinance_tenor_years", 2026).value = 1.0
    edited = debt_set(refinance_tenor_years=[1.0, 1.0, 1.0, 1.0, 1.0])
    model = engine.project(history, edited, debt)
    before = set(engine.project(history, debt_set(), debt).debt.instrument_id)
    assert set(model.debt.instrument_id) < before  # fewer re-issues in the horizon
    reconcile_all(built, wb, model, debt)


@pytest.mark.parametrize("expiry", [date(2027, 6, 30), date(2026, 12, 31)])  # mid-year, and on a year end
def test_a_fractional_tenor_is_flagged_and_a_revolver_refinancing_is_built(tmp_path, expiry):
    history, debt = synthetic_history(), schedule(tranches=rich_notes(), expiry=expiry)
    built, wb = build(tmp_path, history, debt_set(), debt)
    assert set(flags(built, wb).values()) == {0.0}
    input_cell(wb, "refinance_tenor_years", 2025).value = 1.5  # within [1, 40], not whole: the set refuses it
    assert raised(built, wb) == {("whole:refinance_tenor_years", 2025)}
    with pytest.raises(ValueError, match="whole number of years"):
        debt_set(refinance_tenor_years=[1.5, 2.0, 1.0, 1.0, 1.0])
    # The 5b-i refusal is gone (Codex R1): refinancing the draws when the revolver matures is built and live.
    aset = debt_set(revolver_refinance_share=0.5, buybacks_program=[400.0, 0.0, 0.0, 0.0, 0.0])
    built, wb = build(tmp_path / "refi", history, aset, debt)
    model = engine.project(history, aset, debt)
    assert "revolver/refi" in set(model.debt.instrument_id)
    reconcile_all(built, wb, model, debt)


@pytest.mark.parametrize("mechanical", [True, False])
def test_a_synthetic_bridge_reproduces_the_engine_plan_line_by_line(tmp_path, mechanical):
    # Codex S2, S6: two waterfalls (disclosed repurchases first, from the programs approved by their date; the
    # rest from every program that counts, cited before assumed), reconciled with every statement.
    history, debt, auth = synthetic_history(), schedule(tranches=notes()), bridge_auth()
    aset = bridge_set(mechanical)
    built, wb = build(tmp_path, history, aset, debt, authorization=auth)
    model = engine.project(history, aset, debt, authorization=auth)
    reconcile_all(built, wb, model, debt)
    assert reconcile_bridge(wb, model, auth) == len(model.buybacks.index) * 5
    assert set(flags(built, wb).values()) == {0.0}
    plan = model.buybacks
    assert wb["Bridge"].cell(sheet_rows(wb, "Bridge")["mechanical"], 3).value == int(mechanical)
    assert plan.loc["authorization_added", 2026] == 200.0  # $1 assumed: no program and not added (O10, D-056)
    added = f"{year_columns(model)[2026]}{sheet_rows(wb, 'Bridge')['authorization_added']}"
    assert Evaluator(wb).value("Bridge", added) == 200.0  # exactly: the $1 is inside the tolerance (O10)
    assert "remaining assumed FY2026" not in plan.index
    if mechanical:  # every path of the plan is reached
        assert plan.loc["program", 2025] == 120.0 and plan.loc["offset", 2025] == 20.0  # floors bind
        assert plan.loc["program_cut", 2026] == pytest.approx(70.0) and plan.loc["program_cut", 2028] > 0.0
        assert plan.loc["remaining 2028-09", 2028] == 0.0 and plan.loc["remaining assumed FY2027", 2028] == 0.0
        assert plan.loc["remaining assumed FY2029", 2029] == pytest.approx(400.0)


@pytest.mark.parametrize("key, year, value", [
    ("buybacks_program", 2027, 70.0), ("buybacks_program", 2025, 0.0), ("buyback_new_authorization", 2027, 0.0),
    ("buyback_new_authorization", 2028, 2.0), ("buybacks_offset", 2026, 40.0)])  # fmt: skip
def test_a_repurchase_edit_matches_a_fresh_engine_run_without_a_rebuild(tmp_path, key, year, value):
    # Codex S1: the plan, cash and debt follow an edited repurchase assumption in a mechanical set.
    history, debt, auth = synthetic_history(), schedule(tranches=notes()), bridge_auth()
    aset = bridge_set()
    built, wb = build(tmp_path, history, aset, debt, authorization=auth)
    edited = edit_set(aset, key, year - 2024, value)
    model = engine.project(history, edited, debt, authorization=auth)
    before = engine.project(history, aset, debt, authorization=auth)
    lines = list(authorization.PLAN_LINES)  # the programs' rows differ when an assumed one appears or goes
    assert (model.buybacks.loc[lines] - before.buybacks.loc[lines]).abs().to_numpy().max() > 1e-3
    input_cell(wb, key, year).value = value
    reconcile_all(built, wb, model, debt)
    reconcile_bridge(wb, model, auth)
    assert set(flags(built, wb).values()) == {0.0}


@pytest.mark.parametrize("program_2025, approved_2026", [(110.0, date(2026, 2, 15)), (120.0, date(2025, 11, 30))])
def test_a_cited_fact_changed_in_the_fixture_moves_the_bridge_as_a_fresh_engine_run(tmp_path, program_2025,
                                                                                      approved_2026):  # fmt: skip
    # Codex S6: a disclosed purchase, or an approval moved into the first year, edited on the protected sheet in
    # this test only (the cited facts are not assumptions), against the engine on the bridge changed the same way.
    history, debt, aset = synthetic_history(), schedule(tranches=notes()), bridge_set()
    built, wb = build(tmp_path, history, aset, debt, authorization=bridge_auth())
    changed = bridge_auth(program_2025, approved_2026)
    model = engine.project(history, aset, debt, authorization=changed)
    rows, ws = sheet_rows(wb, "Bridge"), wb["Bridge"]
    ws[f"D{rows['known:program']}"] = program_2025  # FY2025, column D
    ws[f"C{rows['approved:2026-02']}"] = approved_2026
    reconcile_all(built, wb, model, debt)
    reconcile_bridge(wb, model, changed)
    assert set(flags(built, wb).values()) == {0.0}


def test_repurchases_the_engine_would_refuse_raise_a_flag_in_their_year(tmp_path):
    # Codex S3: an explicit set's repurchases below the disclosed ones or above the authorizations, and disclosed
    # purchases a later program would have to cover (any set), are refused by the engine and flagged in that year;
    # the formulas still show the capped amounts.
    history, debt, auth = synthetic_history(), schedule(tranches=notes()), bridge_auth()
    explicit, mechanical = bridge_set(False), bridge_set()
    built, wb = build(tmp_path, history, explicit, debt, authorization=auth)
    rows, ws = sheet_rows(wb, "Bridge"), wb["Bridge"]
    cols = year_columns(engine.project(history, explicit, debt, authorization=auth))
    for key, year, value, flag, match in (
        ("buybacks_program", 2025, 100.0, "bridge:floor", "below the purchases already disclosed"),
        ("buybacks_offset", 2025, 10.0, "bridge:floor", "below the purchases already disclosed"),
        ("buybacks_program", 2027, 500.0, "bridge:cap", "the authorizations allow"),
    ):
        with pytest.raises(ValueError, match=match):
            engine.project(history, edit_set(explicit, key, year - 2024, value), debt, authorization=auth)
        engine.project(history, edit_set(mechanical, key, year - 2024, value), debt, authorization=auth)  # capped
        cell = input_cell(wb, key, year)
        original, cell.value = cell.value, value
        assert raised(built, wb) == {(flag, year)}, (key, year)
        assert counts(built, wb) == {"flags": 1.0, "invalid_inputs": 1.0, "integrity_failures": 0.0}
        assert Evaluator(wb).value("Bridge", f"{cols[year]}{rows['refused']}") == 1.0  # the year is marked
        cell.value = original
    assert set(flags(built, wb).values()) == {0.0}
    # N2, in every set: 2026's disclosure (through 2026-01-31) above what the programs approved by then have left.
    ws[f"E{rows['known:program']}"] = 60.0
    changed = replace(auth, known=(auth.known[0], replace(auth.known[1], program=60.0)))
    for aset in (explicit, mechanical):
        with pytest.raises(ValueError, match="a later authorization cannot cover earlier purchases"):
            engine.project(history, aset, debt, authorization=changed)
    assert raised(built, wb) == {("bridge:approval", 2026)}
    # The mode is locked; a value other than 0 or 1 is flagged.
    ws[f"E{rows['known:program']}"] = 25.0
    ws[f"C{rows['mechanical']}"] = 0.5
    assert raised(built, wb) == {("opening:bridge_mode", 2024)}


def test_a_set_the_engine_refuses_gets_no_workbook(tmp_path):
    aset = assumption_set(horizon=2, impairment_goodwill=[0.0, 1e6])
    with pytest.raises(ValueError, match="the set drives goodwill"):
        excel.build_workbook(synthetic_history(), aset, schedule(tranches=notes()), tmp_path / "x.xlsx")
    assert not (tmp_path / "x.xlsx").exists()


def test_the_evaluator_follows_excel_precedence_and_refuses_what_it_does_not_know():
    wb = Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["A2"], ws["A3"] = 2.0, 3.0, 4.0
    cases = {"=-A1*A2+A3": -2.0, "=A1-A2-A3": -5.0, "=A3/A1/A1": 1.0, "=A1*-A2": -6.0, "=SUM(A1:A3)": 9.0,
             "=MIN(A1,A2)-MAX(A1:A3)": -2.0, "=IF(A1<A2,ABS(-A3),1/0)": 4.0, "=IF(AND(A1>0,OR(A2<0,A3>0)),1,0)": 1.0,
             "=(A1+A2)*A3": 20.0, "=-(A1+A2)": -5.0, "=A1*1E-06": 2e-06, "=-SUM(S!A1:A2)": -5.0,
             "=INT(A2/A1)": 1.0, "=INT(-A2/A1)": -2.0, "=DATE(2024,13,1)": serial(date(2025, 1, 1)),
             "=DATE(2025,3,0)": serial(date(2025, 2, 28)), "=DATE(2025,2,29)": serial(date(2025, 3, 1)),
             "=MIN(DATE(2025,2,29),DATE(2025,3,0))": serial(date(2025, 2, 28)),
             "=MIN(DATE(2028,2,29),DATE(2028,3,0))": serial(date(2028, 2, 29)),
             "=YEAR(A4)+MONTH(A4)+DAY(A4)": 2024.0 + 2.0 + 29.0}  # fmt: skip
    ws["A4"] = date(2024, 2, 29)
    for formula, expected in cases.items():
        ws["B1"] = formula
        assert Evaluator(wb).value("S", "B1") == expected, formula
    for formula in ("=A9+1", "=ROUND(A1,0)", '="x"&"y"', "=A1^2"):
        ws["B1"] = formula
        with pytest.raises(ValueError):
            Evaluator(wb).value("S", "B1")
