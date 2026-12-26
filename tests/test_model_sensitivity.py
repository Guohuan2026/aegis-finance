"""One-driver sensitivity (M2 increment 4; D-037). Synthetic data only."""

import pytest
from model_support import assumption_set, schedule, synthetic_history

from aegis.model import assumptions as asm
from aegis.model import engine, sensitivity


def test_a_shock_moves_one_driver_in_every_year_and_marks_it_unjudged():
    base = assumption_set(horizon=3, gross_margin=[0.40, 0.41, 0.42])
    moved = sensitivity.shocked(base, "gross_margin", 0.01)
    assert moved.get("gross_margin").values == pytest.approx((0.41, 0.42, 0.43), abs=1e-15)
    assert moved.get("gross_margin").basis == asm.PENDING
    assert moved.get("gross_margin").source_ref == "sensitivity: judgment:test +0.01"
    assert [x for x in moved.assumptions if x.key != "gross_margin"] == [
        x for x in base.assumptions if x.key != "gross_margin"
    ]
    assert moved.status == "draft" and moved.set_id != base.set_id and "not a scenario" in moved.label
    # J13 (D-039): the step holds in every forecast year, and every label says so.
    assert moved.scenario == "test, gross_margin +0.01 sustained"
    assert "gross_margin +0.01 sustained in every forecast year" in moved.label
    assert moved.get("gross_margin").rationale.endswith("in every forecast year (sustained)")


def test_year_one_net_income_moves_by_the_hand_derived_amount():
    # Year-1 interest sits on opening balances, which a shock cannot change, so one extra point of gross
    # margin adds exactly 0.01 x revenue x (1 - tax rate) to year-1 net income.
    history, debt, base = synthetic_history(), schedule(), assumption_set(horizon=2)
    up = engine.project(history, sensitivity.shocked(base, "gross_margin", 0.01), debt)
    m = engine.project(history, base, debt)
    y = m.years[0]
    expected = 0.01 * m.income_statement.loc["revenue", y] * (1 - base.value("tax_rate", 1))
    assert up.income_statement.loc["net_income", y] - m.income_statement.loc["net_income", y] == pytest.approx(
        expected, rel=1e-9
    )


def test_controlled_one_driver_moves_derived_by_hand():
    # VALIDATION §2. Year 1 of the synthetic set: revenue 1,000 x 1.10 = 1,100, gross margin 40%, SG&A 20%,
    # tax 25%. Year-1 interest sits on opening balances, so none of these steps changes it.
    history, debt, base = synthetic_history(), schedule(), assumption_set(horizon=1)
    m = engine.project(history, base, debt)

    def delta(key, step, frame, line):
        moved = engine.project(history, sensitivity.shocked(base, key, step), debt)
        return getattr(moved, frame).loc[line, 2025] - getattr(m, frame).loc[line, 2025]

    def exact(x):
        return pytest.approx(x, rel=1e-12, abs=1e-9)

    # One more point of growth: revenue +10, operating income +10 x (0.40 - 0.20) = 2, net income +1.5.
    assert delta("revenue_growth", 0.01, "income_statement", "revenue") == exact(10.0)
    assert delta("revenue_growth", 0.01, "income_statement", "net_income") == exact(1.5)
    # 36.5 more days of receivables: +0.1 x 1,100 = 110 tied up, paid out of operating cash; no income effect.
    assert delta("dso_days", 36.5, "balance_sheet", "accounts_receivable") == exact(110.0)
    assert delta("dso_days", 36.5, "cash_flow", "cfo") == exact(-110.0)
    assert delta("dso_days", 36.5, "valve", "cash_before_valve") == exact(-110.0)
    assert delta("dso_days", 36.5, "income_statement", "net_income") == exact(0.0)
    # One more point of capex: +11 spent; depreciation sits on opening PP&E, so PP&E rises by all of it.
    assert delta("capex_pct_revenue", 0.01, "cash_flow", "capex") == exact(-11.0)
    assert delta("capex_pct_revenue", 0.01, "balance_sheet", "ppe_net") == exact(11.0)
    assert delta("capex_pct_revenue", 0.01, "valve", "cash_before_valve") == exact(-11.0)
    # One more point of tax on the same pre-tax income.
    pretax = m.income_statement.loc["pretax_income", 2025]
    assert delta("tax_rate", 0.01, "income_statement", "net_income") == exact(-0.01 * pretax)


def test_unknown_drivers_and_out_of_range_steps_are_refused_not_clipped():
    base = assumption_set(horizon=2, capex_pct_revenue=0.003)
    with pytest.raises(ValueError, match="unknown driver"):
        sensitivity.shocked(base, "not_a_driver", 0.01)
    with pytest.raises(ValueError, match="outside"):
        sensitivity.shocked(base, "capex_pct_revenue", -0.005)
    t = sensitivity.table(synthetic_history(), base, schedule(), {"capex_pct_revenue": (-0.005, 0.005)})
    assert "outside" in t.note[1] and pd_isna(t.cumulative_net_income[1])
    assert t.note[2] == ""


def test_the_table_starts_with_the_unshocked_set_and_every_row_balances():
    history, debt, base = synthetic_history(), schedule(), assumption_set(horizon=3)
    t = sensitivity.table(history, base, debt)
    assert list(t.columns) == sensitivity.COLUMNS
    assert (t.driver[0], t.step[0], t.set_id[0]) == ("(none)", 0.0, base.set_id[:12])
    assert len(t) == 1 + sum(len(steps) for steps in sensitivity.DEFAULT_SHOCKS.values())
    assert (t.note == "").all()  # every shocked projection passes its accounting checks
    assert (t.first_funding_gap_year[0], t.first_cash_floor_breach_year[0], t.first_debt_service_shortfall_year[0]) == (
        "none", "none", "none")  # fmt: skip
    assert t.cumulative_net_income[0] == pytest.approx(
        engine.project(history, base, debt).income_statement.loc["net_income"].sum(), rel=1e-15
    )
    margin = t[t.driver == "gross_margin"].set_index("step").cumulative_net_income
    assert margin[-0.02] < margin[-0.01] < t.cumulative_net_income[0] < margin[0.01] < margin[0.02]
    assert t.set_id.nunique() == len(t)


def pd_isna(x) -> bool:
    return x is None or x != x
