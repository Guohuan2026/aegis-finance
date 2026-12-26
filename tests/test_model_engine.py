"""M2 engine: a hand-derived known answer (E2) and deterministic edge cases. Synthetic data only."""

from datetime import date

import pytest
from model_support import AS_OF, BASE_DATE, assumption_set, schedule, short_term, synthetic_history

from aegis import cli
from aegis.model import benchmark, engine
from aegis.model.schedules import DebtSchedule, Tranche, tier


def run(**changes):
    horizon = changes.pop("horizon", 1)
    debt = changes.pop("debt", None) or schedule()
    history = synthetic_history(changes.pop("bs", None))
    return engine.project(history, assumption_set(horizon=horizon, **changes), debt)


def approx(x):
    return pytest.approx(x, rel=1e-12, abs=1e-9)


def test_one_year_known_answer_derived_by_hand():
    """FY2025 from the synthetic FY2024 balance sheet; every number below is worked out by hand."""
    m = run()
    inc, bs, cf, valve = (f[2025] for f in (m.income_statement, m.balance_sheet, m.cash_flow, m.valve))
    # Revenue 1000 x 1.10; gross profit 40%; SG&A 20%; other operating -10.
    assert inc.revenue == approx(1100.0)
    assert inc.cogs == approx(-660.0)
    assert inc.operating_income == approx(440.0 - 220.0 - 10.0)
    # Interest: t1 (100 at 5%) to its 2025-07-02 maturity, 183/365 of the year; t2 (300 at 4%) all year;
    # half of t1 re-issued at 6% from 2025-07-02, 182/365; revolver 5% x 20 opening; cash 2% x 100 opening.
    notes = 100 * 0.05 * 183 / 365 + 300 * 0.04 + 50 * 0.06 * 182 / 365
    assert inc.interest_expense_notes == approx(-notes)
    assert inc.interest_expense_short_term == approx(-1.0)
    assert inc.interest_income_cash == approx(2.0)
    pretax = 210.0 + (2.0 - notes - 1.0) - 5.0
    assert inc.pretax_income == approx(pretax)
    assert inc.net_income == approx(pretax * 0.75)
    # Working capital: DSO 36.5 -> 10% of revenue; DIO 73 -> 20% of COGS; DPO 36.5 -> 10% of COGS.
    assert (bs.accounts_receivable, bs.inventory, bs.accounts_payable) == (approx(110.0), approx(132.0), approx(66.0))
    assert (bs.prepaid_other_current, bs.accrued_liabilities) == (approx(22.0), approx(44.0))
    # PP&E 500 + capex 66 - depreciation 10% x 500; intangibles 50 - 5.
    assert bs.ppe_net == approx(516.0)
    assert bs.intangibles == approx(45.0)
    # CFO = NI + 50 + 5 + stock comp 11 + working capital (-30 - 72 - 2 + 16 + 4).
    cfo = pretax * 0.75 + 50 + 5 + 11 - 84
    assert cf.cfo == approx(cfo)
    # Before the valve: 100 + CFO - capex 66 + re-issue 50 - maturity 100 - dividends 55 - buybacks 30.
    before = 100 + cfo - 66 + 50 - 100 - 55 - 30
    assert valve.cash_before_valve == approx(before)
    # Below the 80 minimum: draw the shortfall (capacity 200 - 20 drawn = 180 available).
    assert valve.available == approx(180.0)
    assert valve.draw == approx(80 - before)
    assert bs.short_term_debt == valve.revolver_closing == approx(20 + 80 - before)
    assert bs.cash == approx(80.0)
    assert valve.funding_gap == 0.0
    # Liquidity: cash plus the committed capacity left. Debt due: t1's 100 less the 50 re-issued, paid (J9).
    assert valve.liquidity == approx(80.0 + 200 - (20 + 80 - before))
    assert (valve.debt_due, valve.debt_service_shortfall) == (50.0, 0.0)
    # Debt: t2 300 + re-issue 50, nothing due within the next year.
    assert (bs.current_ltd, bs.long_term_debt) == (0.0, approx(350.0))
    # Equity 380 + NI - 55 - 30 + 11; the balance sheet balances at 1,045.
    assert bs.total_equity == approx(380 + pretax * 0.75 - 55 - 30 + 11)
    assert bs.total_assets == approx(1045.0)
    assert bs.total_liabilities_and_equity == approx(1045.0)
    assert (m.checks.status == "pass").all(), m.checks[m.checks.status != "pass"]


def test_shortfall_beyond_capacity_is_a_funding_gap_not_new_money():
    m = run(buybacks_program=400.0, horizon=2)
    valve, bs = m.valve, m.balance_sheet
    assert valve.loc["revolver_closing", 2025] == pytest.approx(200.0)  # the revolver is full
    assert bs.loc["cash", 2025] < 0  # the shortfall stays visible in cash
    assert valve.loc["funding_gap", 2025] == pytest.approx(-bs.loc["cash", 2025])
    assert valve.loc["draw", 2026] == 0.0  # nothing left to draw
    assert (m.checks.status == "pass").all(), m.checks[m.checks.status != "pass"]


def test_at_the_revolvers_expiry_its_draws_are_repaid_and_nothing_new_is_drawn():
    # The facility ends 2025-10-21, 294 days into FY2025. J9 (D-042): the 20 drawn is repaid that day, with
    # interest to it; renewal is not assumed (D-033), so the known-answer year's shortfall stays in cash.
    base, m = run(), run(debt=schedule(expiry=date(2025, 10, 21)))
    v = m.valve[2025]
    assert (v.capacity, v.available, v.draw) == (0.0, 0.0, 0.0)
    assert (v.due_at_expiry, v.revolver_closing) == (20.0, 0.0)
    interest = 0.05 * 20 * 294 / 365
    assert m.income_statement.loc["interest_expense_short_term", 2025] == approx(-interest)
    # The known answer's cash before the year end, less the 20 repaid, plus the interest saved after tax.
    before = base.valve.loc["cash_before_valve", 2025] - 20 + 0.75 * (1.0 - interest)
    assert v.cash_before_valve == approx(before)
    assert m.balance_sheet.loc["cash", 2025] == approx(before)
    assert v.min_cash_shortfall == approx(80.0 - before)
    assert (v.funding_gap, v.debt_service_shortfall) == (0.0, 0.0)  # cash is still positive, and the debt was paid
    assert m.cash_flow.loc["short_term_net", 2025] == -20.0
    assert (m.checks.status == "pass").all(), m.checks[m.checks.status != "pass"]


@pytest.mark.parametrize(("expiry", "capacity"), [(date(2025, 12, 31), 0.0), (date(2026, 1, 1), 200.0)])
def test_the_revolver_counts_only_before_its_maturity_date(expiry, capacity):
    assert run(debt=schedule(expiry=expiry)).valve.loc["capacity", 2025] == capacity


def test_surplus_repays_the_revolver_first_then_stays_in_cash():
    m = run(min_cash=0.0, buybacks_program=0.0, refinance_share=1.0, horizon=3)
    assert m.valve.loc["repay_revolver", 2025] == pytest.approx(20.0)
    assert (m.balance_sheet.loc["short_term_debt", [2025, 2026, 2027]] == 0.0).all()
    assert (m.balance_sheet.loc["cash", [2025, 2026, 2027]] > 0).all()
    assert (m.checks.status == "pass").all()


def test_commercial_paper_uses_the_revolvers_capacity_and_bank_lines_are_not_liquidity():
    # Opening short-term debt 70: commercial paper 30 and bank borrowings 40, no revolver draws (J5, D-042).
    # The known-answer year's shortfall draws the revolver; the capacity left is 200 - 30 = 170.
    base, m = run(), run(debt=schedule(valve=0.0, cp=30.0, bank=40.0), bs=short_term(70.0))
    inc, v = m.income_statement[2025], m.valve[2025]
    assert inc.interest_expense_short_term == approx(-0.05 * 70)  # cp_rate and bank_rate default to 5% here
    before = base.valve.loc["cash_before_valve", 2025] - 0.75 * (3.5 - 1.0)
    assert v.cash_before_valve == approx(before)
    assert v.available == approx(170.0)
    assert v.draw == approx(80 - before)
    assert (v.revolver_closing, v.cp_closing, v.bank_closing) == (approx(80 - before), 30.0, 40.0)
    assert m.balance_sheet.loc["short_term_debt", 2025] == approx(70 + 80 - before)
    assert v.undrawn_committed == approx(170 - (80 - before))
    assert v.liquidity == approx(80 + 170 - (80 - before))  # the bank lines add nothing
    assert (m.checks.status == "pass").all(), m.checks[m.checks.status != "pass"]


def test_surplus_repays_only_revolver_draws_and_bank_borrowings_fall_due_per_their_rollover():
    # Revolver 20, commercial paper 30, bank borrowings 40; no minimum cash and no buybacks. Surplus repays
    # the revolver draws only: commercial paper and bank borrowings are repaid when due (L1, D-042).
    m = run(debt=schedule(valve=20.0, cp=30.0, bank=40.0), bs=short_term(90.0), min_cash=0.0, buybacks_program=0.0)
    v = m.valve[2025]
    assert v.cash_before_valve > 20
    assert (v.repay_revolver, v.bank_due) == (20.0, 0.0)  # the synthetic set rolls all bank borrowings
    assert (v.revolver_closing, v.cp_closing, v.bank_closing) == (0.0, 30.0, 40.0)
    assert m.balance_sheet.loc["cash", 2025] == approx(v.cash_before_valve - 20)
    assert (m.checks.status == "pass").all(), m.checks[m.checks.status != "pass"]
    # Rolling 25%: three quarters of the 40 falls due at the year end, a full year's interest at 7%.
    m = run(debt=schedule(valve=20.0, cp=30.0, bank=40.0), bs=short_term(90.0), min_cash=0.0, buybacks_program=0.0,
            bank_rollover_share=0.25, bank_rate=0.07)  # fmt: skip
    v, bank = m.valve[2025], m.debt[m.debt.instrument_id == "bank_borrowings"].iloc[0]
    assert (v.bank_due, v.bank_closing, bank.repaid, bank.interest) == (30.0, 10.0, 30.0, approx(0.07 * 40))
    assert (v.principal_due_gross, v.refinanced_or_rolled) == (approx(100 + 40), approx(50 + 10))
    assert (m.checks.status == "pass").all(), m.checks[m.checks.status != "pass"]


def test_at_expiry_draws_are_refinanced_or_repaid_and_commercial_paper_is_rolled_or_repaid():
    """J9 (D-042), by hand. The revolver ends 2025-07-02, 183 days into FY2025, with 20 drawn, commercial
    paper 30 and bank borrowings 40. Assumed: half the draws refinanced as a note at 6% for 5 years; 40% of
    the commercial paper rolled over; the rest repaid that day. Bank borrowings are not tied to the
    revolver: 25% roll over at the year end and 30 is repaid then. Rates: draws 5%, paper 4%, bank 7%."""
    m = run(debt=schedule(valve=20.0, cp=30.0, bank=40.0, expiry=date(2025, 7, 2)), bs=short_term(90.0),
            revolver_refinance_share=0.5, cp_rollover_after_expiry=0.4, bank_rollover_share=0.25, cp_rate=0.04,
            bank_rate=0.07)  # fmt: skip
    inc, bs, cf, v = (f[2025] for f in (m.income_statement, m.balance_sheet, m.cash_flow, m.valve))
    assert (v.due_at_expiry, v.bank_due) == (approx(20 + 18), approx(30.0))
    short = 0.05 * 20 * 183 / 365 + 0.04 * (30 * 183 + 12 * 182) / 365 + 0.07 * 40
    assert inc.interest_expense_short_term == approx(-short)
    refi = m.debt[m.debt.instrument_id == "revolver/refi"].iloc[0]
    assert (refi.issued, refi.coupon, refi.maturity) == (10.0, 0.06, date(2030, 7, 2))
    assert refi.interest == approx(10 * 0.06 * 182 / 365)
    notes = 100 * 0.05 * 183 / 365 + 300 * 0.04 + 50 * 0.06 * 182 / 365 + refi.interest
    assert inc.interest_expense_notes == approx(-notes)
    assert cf.ltd_issued == approx(50 + 10)  # t1's re-issue and the refinanced draws
    assert (v.capacity, v.available, v.draw) == (0.0, 0.0, 0.0)  # nothing new after the expiry
    assert v.cash_before_valve == approx(100 + cf.cfo + cf.cfi + 60 - 100 - 38 - 30 - 55 - 30)
    assert (v.revolver_closing, v.cp_closing, v.bank_closing) == (0.0, approx(12.0), approx(10.0))
    assert bs.short_term_debt == approx(22.0)
    # Gross principal due: t1's 100, the 20 drawn, the 30 of paper and the 40 at the bank. Re-issued,
    # refinanced or rolled: 50 + 10 + 12 + 10. The distributions leave cash below zero (a pro forma
    # funding need), but the debt due was payable (J9).
    assert (v.principal_due_gross, v.refinanced_or_rolled) == (approx(190.0), approx(82.0))
    assert (v.debt_due, v.debt_service_shortfall) == (approx(108.0), 0.0)
    assert v.funding_gap == approx(-bs.cash) and v.funding_gap > 0
    assert (m.checks.status == "pass").all(), m.checks[m.checks.status != "pass"]


def test_a_debt_service_shortfall_is_reported_apart_from_the_cash_floor():
    # A 400 note due 2025-07-02, not refinanced, no revolver and no short-term debt. Opening cash, operating
    # and investing cash flow cover only part of it: the rest is the modelled debt-service shortfall before
    # distributions (J9, L3; D-042). The funding gap, a pro forma funding need, is larger by the dividends
    # 55 and buybacks 30.
    debt = schedule(capacity=0.0, valve=0.0, tranches=(Tranche("t1", 400.0, 0.05, date(2025, 7, 2)),))
    m = run(debt=debt, bs=short_term(0.0), refinance_share=0.0)
    cf, v = m.cash_flow[2025], m.valve[2025]
    resources = 100 + cf.cfo + cf.cfi
    assert v.debt_due == 400.0
    assert v.debt_service_shortfall == approx(400 - resources) and v.debt_service_shortfall > 0
    assert v.funding_gap == approx(v.debt_service_shortfall + 55 + 30)
    found = benchmark.conclusions(m)
    assert (found["first_debt_service_shortfall_year"], found["first_funding_gap_year"]) == (2025, 2025)
    assert (m.checks.status == "pass").all(), m.checks[m.checks.status != "pass"]


def test_refinanced_debt_is_never_a_debt_service_shortfall_even_when_operations_exhaust_the_cash():
    # Capex of 90% of revenue takes opening cash plus operating and investing cash flow below zero. A 400
    # note re-issued in full at its maturity is not debt due, so there is no debt-service shortfall; the
    # gap is still a funding need. Not re-issued, all 400 is short: nothing is left to pay it (J9, D-042).
    debt = schedule(capacity=0.0, valve=0.0, tranches=(Tranche("t1", 400.0, 0.05, date(2025, 7, 2)),))
    rolled = run(debt=debt, bs=short_term(0.0), refinance_share=1.0, capex_pct_revenue=0.9)
    cf, v = rolled.cash_flow[2025], rolled.valve[2025]
    assert 100 + cf.cfo + cf.cfi < 0
    assert (v.debt_due, v.debt_service_shortfall) == (0.0, 0.0)
    assert v.funding_gap == approx(-(100 + cf.cfo + cf.cfi - 55 - 30)) and v.funding_gap > 0
    repaid = run(debt=debt, bs=short_term(0.0), refinance_share=0.0, capex_pct_revenue=0.9).valve[2025]
    assert (repaid.debt_due, repaid.debt_service_shortfall) == (400.0, 400.0)
    assert (rolled.checks.status == "pass").all(), rolled.checks[rolled.checks.status != "pass"]


@pytest.mark.parametrize("description", ["Unsecured term loan", "Bank commercial paper facility", ""])
def test_a_short_term_row_must_name_exactly_one_tier(description):
    with pytest.raises(ValueError, match="tier; expected one of"):
        tier(description)


def test_short_term_rows_are_read_by_their_cited_descriptions():
    assert tier("U.S. commercial paper") == "cp"
    assert tier("Short-term foreign bank borrowings against lines of credit") == "bank"
    assert tier("Borrowings under the revolving credit facility") == "revolver"


def test_draws_on_a_revolver_that_ended_before_the_base_date_are_refused():
    with pytest.raises(ValueError, match="but the revolver ended on 2024-06-30"):
        DebtSchedule(BASE_DATE, "x", (), 0.0, 0.0, 20.0, 200.0, 0.0, date(2024, 6, 30))
    with pytest.raises(ValueError, match="cp_opening is negative"):
        DebtSchedule(BASE_DATE, "x", (), -1.0, 0.0, 0.0, 200.0, 0.0)
    # Exactly on the base date is refused too; a day later is accepted (D-044, O6).
    with pytest.raises(ValueError, match="but the revolver ended on 2024-12-31"):
        DebtSchedule(BASE_DATE, "x", (), 0.0, 0.0, 20.0, 200.0, 0.0, BASE_DATE)
    DebtSchedule(BASE_DATE, "x", (), 0.0, 0.0, 20.0, 200.0, 0.0, date(2025, 1, 1))


def test_opening_revolver_draws_above_their_own_commitment_are_refused():
    # Guohuan's decision O8 B (D-056): a lender does not lend past its commitment, so such inputs are wrong.
    with pytest.raises(ValueError, match=r"revolver draws of 200\.5 \$m at 2024-12-31 are above the 200\.0 \$m "):
        DebtSchedule(BASE_DATE, "x", (), 0.0, 0.0, 200.5, 200.0, 0.0)
    with pytest.raises(ValueError, match=r"above the 0\.0 \$m commitment: wrong inputs \(O8, D-056\)"):
        DebtSchedule(BASE_DATE, "x", (), 0.0, 0.0, 20.0, 0.0, 0.0)  # draws with no facility
    at_limit = DebtSchedule(BASE_DATE, "x", (), 0.0, 0.0, 200.0, 200.0, 0.0)  # exactly at it is accepted
    assert at_limit.unbacked_cp == 0.0 and cli.unbacked_line(at_limit) is None


def test_paper_above_its_backstop_is_accepted_flagged_and_leaves_nothing_to_draw():
    # O8 B (D-056): paper above what the commitment leaves after the draws stays as cited, is flagged as unbacked,
    # and leaves no capacity, so cash below the minimum is a shortfall, never a draw.
    debt = schedule(capacity=200.0, valve=150.0, cp=80.0)
    assert debt.unbacked_cp == 30.0
    assert cli.unbacked_line(debt) == ("unbacked commercial paper: 30.0 $m at the base date is above the revolver's "
                                       "backstop; accepted as cited, with no capacity left to draw (O8)")  # fmt: skip
    m = run(debt=debt, bs=short_term(230.0), min_cash=10_000.0)
    v = m.valve[2025]
    assert v.cp_opening == 80.0 and v.revolver_opening == 150.0 and v.capacity == 200.0
    assert v.available == 0.0 and v.draw == 0.0 and v.min_cash_shortfall > 0.0
    assert schedule(capacity=200.0, valve=150.0, cp=50.0).unbacked_cp == 0.0  # exactly the backstop: backed


def test_a_pre_tax_loss_gives_no_tax_benefit_unless_one_is_assumed():
    # J7 (D-039): a loss year carries no tax benefit by default; tax_rate applies to profits only.
    m = run(gross_margin=0.05)
    inc = m.income_statement[2025]
    assert inc.pretax_income < 0
    assert inc.income_tax == 0.0
    assert inc.net_income == approx(inc.pretax_income)
    assert (m.checks.status == "pass").all()


def test_an_assumed_loss_benefit_is_received_in_cash_the_same_year():
    base, benefit = run(gross_margin=0.05), run(gross_margin=0.05, loss_tax_benefit_rate=0.15)
    pretax = benefit.income_statement.loc["pretax_income", 2025]
    assert pretax == approx(base.income_statement.loc["pretax_income", 2025])  # opening-balance interest
    assert benefit.income_statement.loc["income_tax", 2025] == approx(-0.15 * pretax)  # positive: a benefit
    assert benefit.cash_flow.loc["cfo", 2025] - base.cash_flow.loc["cfo", 2025] == approx(-0.15 * pretax)
    assert (benefit.checks.status == "pass").all()
    # In a profitable year the loss rate plays no part.
    assert run(loss_tax_benefit_rate=0.15).income_statement[2025].equals(run().income_statement[2025])


def test_impairments_reduce_their_named_asset_and_are_added_back_in_operating_cash_flow():
    """K2 (D-040), worked by hand from the known-answer year: goodwill 30, intangibles 4 and PP&E 20."""
    base, m = run(), run(impairment_goodwill=30.0, impairment_intangibles=4.0, impairment_ppe=20.0)
    inc, bs, cf = (f[2025] for f in (m.income_statement, m.balance_sheet, m.cash_flow))
    assert inc.impairment == approx(-54.0)
    assert inc.operating_income == approx(210.0 - 54.0)
    assert (bs.goodwill, bs.intangibles, bs.ppe_net) == (approx(70.0), approx(50 - 5 - 4.0), approx(516.0 - 20.0))
    assert (cf.impairment_goodwill, cf.impairment_intangibles, cf.impairment_ppe) == (30.0, 4.0, 20.0)
    # Non-cash: operating cash flow moves only by the tax on the charge, 25% x 54 = 13.5 (L50).
    assert inc.net_income - base.income_statement.loc["net_income", 2025] == approx(-0.75 * 54.0)
    assert cf.cfo - base.cash_flow.loc["cfo", 2025] == approx(0.25 * 54.0)
    assert (m.checks.status == "pass").all(), m.checks[m.checks.status != "pass"]


def test_restructuring_is_an_operating_cost_paid_in_cash_the_same_year():
    base, m = run(), run(restructuring=-12.0)
    assert m.income_statement.loc["restructuring", 2025] == -12.0
    assert m.income_statement.loc["operating_income", 2025] == approx(210.0 - 12.0)
    assert m.cash_flow.loc["cfo", 2025] - base.cash_flow.loc["cfo", 2025] == approx(-0.75 * 12.0)
    assert (m.checks.status == "pass").all()


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"impairment_goodwill": 150.0}, "drives goodwill from 100.0 to -50.0"),
        ({"impairment_intangibles": 46.0}, "drives intangibles from 50.0 to -1.0"),  # after amortization of 5
        ({"impairment_ppe": 600.0}, "drives ppe_net from 500.0 to -84.0"),
    ],
)
def test_an_impairment_above_the_carrying_balance_is_refused_not_capped(changes, message):
    with pytest.raises(ValueError, match=message):
        run(**changes)


def test_a_negative_impairment_is_refused():
    with pytest.raises(ValueError, match=r"impairment_goodwill: value -1.0 outside \[0.0, inf\]"):
        assumption_set(impairment_goodwill=-1.0)


def ebitda(m, year):
    d_and_a = m.cash_flow.loc["depreciation", year] + m.cash_flow.loc["amortization", year]
    return m.income_statement.loc["operating_income", year] + d_and_a


def test_ebitda_of_exactly_zero_leaves_an_operating_loss_of_d_and_a():
    # VALIDATION §2. Year 1: revenue 1,100, SG&A 220, other operating -10, depreciation 0.10 x 500 = 50 and
    # amortization 5. A gross margin of 175 / 1,100 makes EBITDA zero, so operating income is -55.
    m = run(gross_margin=175 / 1100)
    assert ebitda(m, 2025) == pytest.approx(0.0, abs=1e-9)
    assert m.income_statement.loc["operating_income", 2025] == approx(-55.0)
    assert (m.checks.status == "pass").all(), m.checks[m.checks.status != "pass"]


def test_negative_ebitda_draws_the_valve_then_shows_a_gap_and_never_invents_funding():
    m = run(gross_margin=0.0, horizon=3)  # EBITDA about -175 in year 1, and worse as revenue grows
    assert all(ebitda(m, y) < 0 for y in m.years)
    assert all(m.cash_flow.loc["cfo", y] < 0 for y in m.years)
    assert all(m.income_statement.loc["income_tax", y] == 0.0 for y in m.years)  # no benefit assumed (J7, L40)
    v = m.valve
    assert (v.loc["revolver_closing"] <= v.loc["capacity"] + 1e-9).all()  # never beyond the facility
    assert v.loc["revolver_closing", 2027] == pytest.approx(200.0) and v.loc["funding_gap", 2027] > 0
    assert v.loc["funding_gap", 2027] == pytest.approx(-m.balance_sheet.loc["cash", 2027])
    assert (m.checks.status == "pass").all(), m.checks[m.checks.status != "pass"]
    benchmark = engine.project(synthetic_history(), assumption_set(horizon=3, gross_margin=0.0), schedule(),
                               interest_basis="average")  # fmt: skip
    assert (benchmark.checks.status == "pass").all()


def test_a_note_maturing_on_the_year_end_accrues_the_full_year():
    t1, t2 = Tranche("t1", 100.0, 0.05, date(2025, 12, 31)), Tranche("t2", 300.0, 0.04, date(2030, 6, 30))
    m = run(debt=schedule(tranches=(t1, t2)), refinance_share=0.0)
    row = m.debt[(m.debt.instrument_id == "t1") & (m.debt.fiscal_year == 2025)].iloc[0]
    assert row.interest == pytest.approx(5.0)
    assert row.repaid == 100.0


def test_principal_due_within_the_next_year_is_current():
    t1, t2 = Tranche("t1", 100.0, 0.05, date(2025, 7, 2)), Tranche("t2", 300.0, 0.04, date(2026, 3, 1))
    m = run(debt=schedule(tranches=(t1, t2)), refinance_share=0.0, horizon=2)
    assert m.balance_sheet.loc["current_ltd", 2025] == 300.0
    assert m.balance_sheet.loc["current_ltd", 2026] == 0.0
    assert m.cash_flow.loc["ltd_repaid", 2026] == -300.0


def test_amortization_above_the_intangibles_balance_is_refused_not_capped():
    # J4 (D-039): the set is wrong, so the run stops instead of quietly amortizing less.
    with pytest.raises(ValueError, match=r"FY2026: the set drives intangibles from 10\.0 to -30\.0"):
        run(amortization=40.0, horizon=2)
    m = run(amortization=[40.0, 10.0], horizon=2)  # exactly the balance: allowed
    assert m.balance_sheet.loc["intangibles", 2026] == approx(0.0)
    assert (m.checks.status == "pass").all()


def test_the_opening_balance_sheet_must_foot():
    with pytest.raises(ValueError, match="must foot exactly"):
        engine.project(synthetic_history({"cash": 101}), assumption_set(), schedule())


def test_the_debt_schedule_must_match_the_opening_balance_sheet():
    with pytest.raises(ValueError, match="short-term debt"):
        engine.project(synthetic_history(), assumption_set(), schedule(valve=25.0))


def test_a_set_stamped_with_another_date_is_refused():
    with pytest.raises(ValueError, match="a model stamped D uses the as_of:D history only"):
        engine.project(synthetic_history(), assumption_set(as_of=date(2025, 3, 4)), schedule())


def test_same_inputs_give_the_same_input_hash_and_outputs():
    a, b = run(horizon=5), run(horizon=5)
    assert a.input_hash == b.input_hash
    assert a.balance_sheet.equals(b.balance_sheet)
    assert run(horizon=5, tax_rate=0.26).input_hash != a.input_hash
    assert a.as_of == AS_OF
