"""Interest-convention benchmark (D-006): the average-balance fixed point and the conclusion gate
(J12 and K1; D-039, D-040). Synthetic data only."""

import random
from datetime import date

import pytest
from model_support import assumption_set, direct_history, schedule, synthetic_history

from aegis.model import benchmark, engine

NO_VALVE = {"short_term_debt": 0.0, "total_current_liabilities": 200.0, "total_liabilities": 550.0,
            "total_equity": 400.0}  # fmt: skip


def approx(x):
    return pytest.approx(x, rel=1e-12, abs=1e-9)


def test_average_cash_interest_known_answer_derived_by_hand():
    # No valve and no minimum cash, so only cash interest moves: ic = r (C0 + C1) / 2 with
    # C1 = C0 + X + (1 - tax) ic, where X is every other flow. Solving: ic = r (2 C0 + X) / (2 - r (1 - tax)).
    history, debt = synthetic_history(NO_VALVE), schedule(valve=0.0)
    aset = assumption_set(min_cash=0.0, cash_rate=0.04)
    opening = engine.project(history, aset, debt)
    average = engine.project(history, aset, debt, interest_basis="average")
    r, tax, c0 = 0.04, aset.value("tax_rate", 1), 100.0
    assert opening.valve.loc["cash_before_valve", 2025] > 0  # precondition: the valve never moves
    x = opening.balance_sheet.loc["cash", 2025] - c0 - (1 - tax) * r * c0
    ic = r * (2 * c0 + x) / (2 - r * (1 - tax))
    assert average.income_statement.loc["interest_income_cash", 2025] == approx(ic)
    assert average.balance_sheet.loc["cash", 2025] == approx(c0 + x + (1 - tax) * ic)
    assert (average.checks.status == "pass").all()


def test_average_short_term_interest_is_a_fixed_point():
    aset = assumption_set()  # the known-answer year: the revolver draws at the year end
    m = engine.project(synthetic_history(), aset, schedule(), interest_basis="average")
    v, cash = m.valve[2025], m.balance_sheet.loc["cash", 2025]
    assert v.draw > 0
    assert -m.income_statement.loc["interest_expense_short_term", 2025] == approx(
        aset.value("valve_rate", 1) * (v.revolver_opening + v.revolver_closing) / 2
    )
    assert m.income_statement.loc["interest_income_cash", 2025] == approx(aset.value("cash_rate", 1) * (100 + cash) / 2)
    assert (m.checks.status == "pass").all()
    assert m.interest_basis == "average"


def test_the_model_convention_is_the_default_and_the_basis_is_validated():
    history, aset, debt = synthetic_history(), assumption_set(horizon=3), schedule()
    default = engine.project(history, aset, debt)
    opening = engine.project(history, aset, debt, interest_basis="opening")
    assert default.balance_sheet.equals(opening.balance_sheet) and default.input_hash == opening.input_hash
    assert engine.project(history, aset, debt, interest_basis="average").input_hash != default.input_hash
    with pytest.raises(ValueError, match="interest_basis"):
        engine.project(history, aset, debt, interest_basis="mid-year")


def test_assess_holds_every_conclusion_to_one_tolerance_fixed_by_the_opening_revenue():
    # K1 (D-040): 0.05% of an opening revenue of 1,000 is $0.5m, for both amounts; timings must match.
    assert benchmark.tolerance(1000.0) == 0.5
    model = {"first_funding_gap_year": None, "first_cash_floor_breach_year": None,
             "first_debt_service_shortfall_year": None, "min_liquidity": 500.0, "min_headroom": 100.0}  # fmt: skip
    within = benchmark.assess(model, dict(model, min_liquidity=500.5, min_headroom=99.5), 1000.0)
    assert (within.status == "pass").all()  # exactly one tolerance away still passes
    assert within.set_index("conclusion").tolerance.dropna().to_dict() == {"min_liquidity": 0.5, "min_headroom": 0.5}
    moved = benchmark.assess(model, dict(model, first_funding_gap_year=2027, first_cash_floor_breach_year=2026,
                                         first_debt_service_shortfall_year=2028, min_liquidity=500.6,
                                         min_headroom=99.4), 1000.0)  # fmt: skip
    assert moved.set_index("conclusion").status.to_dict() == {
        "first_funding_gap_year": "fail",
        "first_cash_floor_breach_year": "fail",
        "first_debt_service_shortfall_year": "fail",
        "min_liquidity": "fail",
        "min_headroom": "fail",
    }


def test_compare_runs_the_benchmark_beside_the_model():
    # No minimum cash and no buybacks: the valve is repaid in year 1 and cash builds, so the convention
    # moves minimum liquidity by $0.12m, inside the $0.5m tolerance (0.05% of FY2024 revenue of 1,000).
    history, aset, debt = synthetic_history(), assumption_set(horizon=3, min_cash=0.0, buybacks_program=0.0), schedule()
    table = benchmark.compare(history, aset, debt).set_index("conclusion")
    assert list(table.index) == ["benchmark_valid", *benchmark.TIMINGS, *benchmark.AMOUNTS]
    assert (table.status == "pass").all(), table.to_string()
    assert table.loc["benchmark_valid", "benchmark"] == "converged; every check passes"
    assert table.loc["min_headroom", "tolerance"] == 0.5
    assert table.loc["min_liquidity", "difference"] == pytest.approx(-0.1247, abs=1e-4)


def test_a_convention_that_moves_liquidity_by_more_than_the_tolerance_fails_the_gate():
    # The known-answer year draws $56.5m on the 5% revolver at the year end. On average balances the draws
    # cost 5% x (20 + 77.7) / 2 = 2.44 instead of 1.00, and cash earns 0.20 less: after the 25% tax,
    # minimum liquidity falls by $1.23m, more than the $0.5m tolerance, so the gate fails (K1, D-040).
    history, aset, debt = synthetic_history(), assumption_set(), schedule()
    m, average = engine.project(history, aset, debt), engine.project(history, aset, debt, interest_basis="average")
    table = benchmark.compare(history, aset, debt, m).set_index("conclusion")
    assert table.status.to_dict() == {
        "benchmark_valid": "pass",
        "first_funding_gap_year": "pass",
        "first_cash_floor_breach_year": "pass",
        "first_debt_service_shortfall_year": "pass",
        "min_liquidity": "fail",
        "min_headroom": "fail",
    }
    found, bench = benchmark.conclusions(m), benchmark.conclusions(average)
    assert table.loc["min_liquidity", "difference"] == approx(bench["min_liquidity"] - found["min_liquidity"])
    closing = average.valve.loc["revolver_closing", 2025]  # 77.73: the fixed point's year-end draws
    extra = 0.05 * (20 + closing) / 2 - 0.05 * 20 + 0.02 * 100 - 0.02 * (100 + 80) / 2  # pre-tax
    assert table.loc["min_liquidity", "difference"] == approx(-(1 - 0.25) * extra)  # -1.23


def test_cash_below_the_minimum_is_its_own_conclusion():
    # The expired revolver of the engine tests: FY2025 cash ends below the 80 minimum but above zero, so
    # the floor is breached in FY2025 with no funding gap (J9: reported apart).
    history, aset, debt = synthetic_history(), assumption_set(), schedule(expiry=date(2025, 10, 21))
    found = benchmark.conclusions(engine.project(history, aset, debt))
    assert (found["first_cash_floor_breach_year"], found["first_funding_gap_year"]) == (2025, None)
    table = benchmark.compare(history, aset, debt).set_index("conclusion")
    assert table.loc["first_cash_floor_breach_year", ["model", "benchmark", "status"]].tolist() == [2025, 2025, "pass"]
    assert table.loc["first_funding_gap_year", ["model", "benchmark"]].tolist() == ["none", "none"]
    assert benchmark.conclusions(engine.project(history, assumption_set(), schedule()))[
        "first_cash_floor_breach_year"] is None  # fmt: skip


def test_a_benchmark_that_does_not_converge_fails_and_the_model_is_still_shown(monkeypatch):
    # J12 (D-039): the benchmark is a hard gate. If it cannot be computed its row fails, and the model's
    # own conclusions are shown uncompared rather than hidden.
    history, aset, debt = synthetic_history(), assumption_set(horizon=3), schedule()
    m = engine.project(history, aset, debt)
    monkeypatch.setattr(engine, "FIXED_POINT_PASSES", 0)
    table = benchmark.compare(history, aset, debt, m).set_index("conclusion")
    assert table.loc["benchmark_valid", "status"] == "fail"
    assert "did not converge in 0 passes" in table.loc["benchmark_valid", "benchmark"]
    assert (table.drop("benchmark_valid").status == "n/a").all()
    assert table.loc["min_liquidity", "model"] == benchmark.conclusions(m)["min_liquidity"]
    assert table.benchmark.drop("benchmark_valid").isna().all()


def test_a_benchmark_that_fails_its_own_checks_fails(monkeypatch):
    history, aset, debt = synthetic_history(), assumption_set(), schedule()
    project = engine.project

    def broken(*args, **kwargs):
        result = project(*args, **kwargs)
        if kwargs.get("interest_basis") == "average":
            result.checks.loc[0, "status"] = "fail"
        return result

    monkeypatch.setattr(engine, "project", broken)
    table = benchmark.compare(history, aset, debt).set_index("conclusion")
    assert table.loc["benchmark_valid", ["benchmark", "status"]].tolist() == ["1 of its accounting checks fail", "fail"]
    assert (table.drop("benchmark_valid").status == "n/a").all()


def test_at_expiry_the_benchmark_keeps_the_scheduled_repayment_time_weighted():
    # The revolver ends 2025-07-02 with 20 drawn, repaid that day in both conventions: on average balances
    # only the year-end step (none here: nothing can be drawn after the expiry) counts for half the year.
    history, aset, debt = synthetic_history(), assumption_set(), schedule(expiry=date(2025, 7, 2))
    m, average = engine.project(history, aset, debt), engine.project(history, aset, debt, interest_basis="average")
    scheduled = -0.05 * 20 * 183 / 365
    assert m.valve.loc["draw", 2025] == average.valve.loc["draw", 2025] == 0.0
    assert m.income_statement.loc["interest_expense_short_term", 2025] == approx(scheduled)
    assert average.income_statement.loc["interest_expense_short_term", 2025] == approx(scheduled)
    assert (average.checks.status == "pass").all()


def test_the_bridge_splits_a_failed_minimum_into_the_lines_that_moved():
    # D-041 answer B (Codex): the known-answer year's $1.23m fall in minimum liquidity, line by line. On
    # average balances the extra interest after tax (-1.23, in operating cash flow) is met by larger draws
    # (+1.23), so cash still ends at the minimum and the fall shows as less undrawn capacity (-1.23).
    history, aset, debt = synthetic_history(), assumption_set(), schedule()
    m, average = engine.project(history, aset, debt), engine.project(history, aset, debt, interest_basis="average")
    table = benchmark.bridge(m, average).set_index("conclusion")
    assert list(table.columns) == benchmark.BRIDGE_COLUMNS[1:]
    row = table.loc["min_liquidity"]
    extra = 0.05 * (20 + average.valve.loc["revolver_closing", 2025]) / 2 - 0.05 * 20 + 0.02 * 100 - 0.02 * 90
    assert (row.model_year, row.benchmark_year, row.year_shift) == (2025, 2025, 0.0)
    assert row.difference == approx(-(1 - 0.25) * extra)
    assert row.operating_cash_flow == approx(row.difference)
    draws = average.valve.loc["draw", 2025] - m.valve.loc["draw", 2025]
    assert (row.revolver_draws, row.undrawn_capacity) == (approx(draws), approx(-draws))
    assert draws == pytest.approx(-row.difference, abs=1e-9)  # cash ends at the minimum in both runs
    assert sum(row[k] for k in benchmark.BRIDGE_PARTS) == approx(row.difference)
    full, bridged = benchmark.compare_with_bridge(history, aset, debt, m)
    assert full.equals(benchmark.compare(history, aset, debt, m))
    assert bridged.equals(benchmark.bridge(m, average))


def test_the_bridge_adds_up_over_generated_sets():
    # Generated sets (the invariant tests' generator): the parts always sum to the difference, and the
    # years are each run's own minimum.
    from test_model_invariants import HORIZON, generate

    rng = random.Random("aegis-m2-bridge")
    for _ in range(300):
        values, bs, debt = generate(rng, "bear")
        aset = assumption_set(horizon=HORIZON, **values)
        m = engine.project(direct_history(bs), aset, debt)
        average = engine.project(direct_history(bs), aset, debt, interest_basis="average")
        found, bench = benchmark.conclusions(m), benchmark.conclusions(average)
        for row in benchmark.bridge(m, average).itertuples():
            assert row.difference == pytest.approx(bench[row.conclusion] - found[row.conclusion], abs=1e-9)
            assert sum(getattr(row, k) for k in benchmark.BRIDGE_PARTS) == pytest.approx(row.difference, abs=1e-8)
            floor = average.valve.loc["min_cash"] if row.conclusion == "min_headroom" else 0.0
            assert (average.valve.loc["liquidity"] - floor)[row.benchmark_year] == pytest.approx(bench[row.conclusion])
            assert (row.year_shift == 0.0) == (row.model_year == row.benchmark_year)


def test_when_the_minimum_moves_a_year_the_bridge_names_both_years_and_carries_the_shift():
    # Two years; the model's minimum is FY2025. In a copy of the benchmark, 60 less undrawn capacity in FY2026
    # (48.4 above FY2025) moves its minimum there: the FY2025 parts are unchanged and year_shift carries the rest.
    history, aset, debt = synthetic_history(), assumption_set(horizon=2), schedule()
    m, average = engine.project(history, aset, debt), engine.project(history, aset, debt, interest_basis="average")
    before = benchmark.bridge(m, average).set_index("conclusion").loc["min_liquidity"]
    assert (before.model_year, before.benchmark_year) == (2025, 2025)
    gap = average.valve.loc["liquidity", 2026] - average.valve.loc["liquidity", 2025]
    assert 0 < gap < 60
    for line in ("undrawn_committed", "liquidity"):
        average.valve.loc[line, 2026] -= 60.0
    row = benchmark.bridge(m, average).set_index("conclusion").loc["min_liquidity"]
    assert (row.model_year, row.benchmark_year) == (2025, 2026)
    assert row.year_shift == approx(gap - 60.0)
    assert row.difference == approx(average.valve.loc["liquidity", 2026] - m.valve.loc["liquidity", 2025])
    assert row.drop(["model_year", "benchmark_year", "difference", "year_shift"]).equals(
        before.drop(["model_year", "benchmark_year", "difference", "year_shift"]))  # fmt: skip
    assert sum(row[k] for k in benchmark.BRIDGE_PARTS) == approx(row.difference)
