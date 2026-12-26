"""The repurchase authorization bridge (J6, K4; L5 as amended by Codex, D-042; N1-N7, D-043). Synthetic
data only: every figure below is made up and worked out by hand."""

import math
import random
from dataclasses import replace
from datetime import date, timedelta

import pandas as pd
import pytest
from model_support import CIK, assumption_set, direct_history, schedule, synthetic_history

from aegis.model import assumptions as asm
from aegis.model import authorization, benchmark, engine

K, Q1, Q2, Q3 = "0000000999-25-000001", "0000000999-25-000101", "0000000999-25-000202", "0000000999-25-000303"
ALL = {K, Q1, Q2, Q3}  # the 10-K, then three 10-Qs
M = 1_000_000
RATE, AFTER_TAX = 0.05, 1 - 0.25  # the synthetic revolver rate (valve_rate) and tax rate
AVERAGE = 1 - AFTER_TAX * RATE / 2  # a year-end draw x costs r x / 2 on average balances, which is borrowed too


def row(kind, amount, end, start=None, program=None, accession=K, rounding=100_000, precision="day"):
    return {"event_id": f"{kind}-{end}-{program}-{accession}", "cik": CIK, "accession": accession, "kind": kind,
            "program": program, "period_start": start, "period_end": end, "date_precision": precision,
            "amount": round(amount * M), "rounding": rounding, "citation": "synthetic", "author": "test",
            "approved_by": ""}  # fmt: skip


def frame(*rows) -> pd.DataFrame:
    return pd.DataFrame(list(rows))


FY = date(2025, 1, 1)
BASE_ROWS = (
    row("remaining", 300.0, date(2024, 12, 31), program="2023-01", rounding=1_000_000),
    # Q1: no program purchases yet; offset 5.
    row("program_purchases", 0.0, date(2025, 3, 31), FY, accession=Q1),
    row("offset_purchases", 5.0, date(2025, 3, 31), FY, accession=Q1),
    row("remaining", 300.0, date(2025, 3, 31), program="2023-01", accession=Q1),
    # Q2: a new 200 authorization in May; program purchases of 50 and offset of 20 in the half year.
    row("authorized", 200.0, date(2025, 5, 31), program="2025-05", accession=Q2, rounding=1_000_000, precision="month"),
    row("program_purchases", 50.0, date(2025, 6, 30), FY, accession=Q2),
    row("offset_purchases", 20.0, date(2025, 6, 30), FY, accession=Q2),
    row("remaining", 250.0, date(2025, 6, 30), program="2023-01", accession=Q2),
)


def _with_scenario(aset, scenario):
    items = {a.key: {"values": list(a.values), "basis": a.basis} for a in aset.assumptions}
    return asm.build(cik=aset.cik, scenario=scenario, as_of=aset.as_of, horizon_years=aset.horizon_years, items=items)


def _runs(history, aset, debt, auth, basis="opening"):
    """The run under the bridge and the same set uncapped (no bridge)."""
    return (engine.project(history, aset, debt, interest_basis=basis, authorization=auth),
            engine.project(history, aset, debt, interest_basis=basis))  # fmt: skip


def test_the_bridge_reads_the_programs_in_sequence_and_the_known_purchases():
    auth = authorization.load(frame(*BASE_ROWS), synthetic_history(), ALL)
    assert auth.base_remaining == {"2023-01": 300.0} and auth.budget_at_base == 300.0
    assert [(p.name, p.amount, p.approved, p.year) for p in auth.programs] == [
        ("2023-01", 300.0, None, 1), ("2025-05", 200.0, date(2025, 5, 31), 1)]  # approved in FY2025  # fmt: skip
    assert auth.added == ((1, "2025-05", 200.0, Q2),)
    assert auth.known == (authorization.Known(1, 50.0, 20.0, date(2025, 6, 30), 0.1, Q2),)
    # Later remaining amounts: 300 - 0 at Q1 and 300 - 50 at Q2, the oldest program used first.
    rec = auth.reconciliation
    assert rec.bridged.tolist() == [300.0, 250.0] and (rec.status == "pass").all()
    assert rec.tolerance.tolist() == pytest.approx([1.0 + 0.1 + 0.1, 1.0 + 0.1 + 0.1])


def test_mechanical_purchases_are_floored_by_known_purchases_and_capped_visibly():
    # Budget: 300 at the base date + 200 added in FY2025 = 500. Program assumed 220 a year, offset 10.
    # FY2025: the known 50 uses the old program first (250 left), then the implied 170 (80 left; the new
    #   program untouched): program 220, 280 left; offset max(10, known 20) = 20, none implied (N3).
    # FY2026: 220: the old program's 80, then 140 of the new one; 60 left. FY2027: only 60 of 220: 160 cut.
    auth = authorization.load(frame(*BASE_ROWS), synthetic_history(), ALL)
    aset = _with_scenario(assumption_set(horizon=3, buybacks_program=220.0, buybacks_offset=10.0), "mechanical")
    plan = authorization.plan(auth, aset)
    assert plan.loc["budget_open"].tolist() == pytest.approx([500.0, 280.0, 60.0])
    assert plan.loc["program"].tolist() == pytest.approx([220.0, 220.0, 60.0])
    assert plan.loc["offset"].tolist() == pytest.approx([20.0, 10.0, 10.0])
    assert plan.loc["program_implied"].tolist() == pytest.approx([170.0, 220.0, 60.0])
    assert plan.loc["offset_implied"].tolist() == pytest.approx([0.0, 10.0, 10.0])
    assert plan.loc["program_cut"].tolist() == pytest.approx([0.0, 0.0, 160.0])
    assert plan.loc["budget_close"].tolist() == pytest.approx([280.0, 60.0, 0.0])
    assert plan.loc["remaining 2023-01"].tolist() == pytest.approx([80.0, 0.0, 0.0])
    assert plan.loc["remaining 2025-05"].tolist() == pytest.approx([200.0, 60.0, 0.0])
    # Assumed below the known purchases: the floor lifts FY2025 to them, and only FY2025.
    low = authorization.plan(auth, _with_scenario(assumption_set(horizon=2, buybacks_program=30.0,
                                                                 buybacks_offset=4.0), "mechanical"))  # fmt: skip
    assert (low.loc["program"].tolist(), low.loc["offset"].tolist()) == ([50.0, 30.0], [20.0, 4.0])
    assert low.loc["budget_close", 2] == pytest.approx(500 - 50 - 30)


def test_sensitivity_drafts_of_the_mechanical_set_are_capped_too():
    aset = _with_scenario(assumption_set(), "mechanical, gross_margin +0.01 sustained")
    assert authorization.is_mechanical(aset)
    assert not authorization.is_mechanical(_with_scenario(assumption_set(), "mechanicalish"))
    assert not authorization.is_mechanical(assumption_set())


def test_an_explicit_set_above_the_authorization_or_below_known_purchases_is_refused():
    auth = authorization.load(frame(*BASE_ROWS), synthetic_history(), ALL)
    ok = authorization.plan(auth, assumption_set(horizon=2, buybacks_program=250.0, buybacks_offset=20.0))
    assert ok.loc["budget_close", 2] == pytest.approx(0.0)  # exactly the 500
    with pytest.raises(ValueError, match=r"above the 280\.0 \$m the authorizations allow"):
        authorization.plan(auth, assumption_set(horizon=2, buybacks_program=[220.0, 280.1], buybacks_offset=20.0))
    with pytest.raises(ValueError, match="below the purchases already disclosed through 2025-06-30"):
        authorization.plan(auth, assumption_set(horizon=1, buybacks_program=49.0, buybacks_offset=20.0))
    with pytest.raises(ValueError, match="below the purchases already disclosed"):
        authorization.plan(auth, assumption_set(horizon=1, buybacks_program=60.0, buybacks_offset=19.0))
    # An assumed new authorization makes room: 100 a year more.
    more = authorization.plan(auth, assumption_set(horizon=2, buybacks_program=300.0, buybacks_offset=20.0,
                                                   buyback_new_authorization=100.0))  # fmt: skip
    assert more.loc["authorization_added"].tolist() == pytest.approx([300.0, 100.0])
    assert more.loc["budget_close"].tolist() == pytest.approx([300.0, 100.0])
    # Each assumed program is used after the cited ones (N2): FY2025's 100 is still whole at its year end.
    assert more.loc["remaining assumed FY2025"].tolist() == pytest.approx([100.0, 0.0])
    assert pd.isna(more.loc["remaining assumed FY2026", 1]) and more.loc["remaining assumed FY2026", 2] == 100.0


def test_rows_from_filings_after_the_models_date_are_not_used():
    # Only the 10-K and Q1 accepted by the close of D: no new authorization, known purchases from Q1 only.
    auth = authorization.load(frame(*BASE_ROWS), synthetic_history(), {K, Q1})
    assert auth.known == (authorization.Known(1, 0.0, 5.0, date(2025, 3, 31), 0.1, Q1),)
    assert auth.added == () and auth.reconciliation.bridged.tolist() == [300.0]
    # Only the 10-K: nothing known after the base date.
    auth = authorization.load(frame(*BASE_ROWS), synthetic_history(), {K})
    assert auth.known == () and auth.reconciliation.empty


def test_purchases_use_the_oldest_program_first():
    # Old program 100 left; a new 200 approved in February; 150 bought by June: the old one is used up
    # and 150 of the new one is left.
    rows = frame(
        row("remaining", 100.0, date(2024, 12, 31), program="2022-07"),
        row("authorized", 200.0, date(2025, 2, 28), program="2025-02", accession=Q1),
        row("program_purchases", 150.0, date(2025, 6, 30), FY, accession=Q2),
        row("offset_purchases", 0.0, date(2025, 6, 30), FY, accession=Q2),
        row("remaining", 0.0, date(2025, 6, 30), program="2022-07", accession=Q2),
        row("remaining", 150.0, date(2025, 6, 30), program="2025-02", accession=Q2),
    )
    auth = authorization.load(rows, synthetic_history(), ALL)
    assert auth.reconciliation.bridged.tolist() == [0.0, 150.0]
    assert (auth.reconciliation.status == "pass").all()


def test_a_bridge_that_does_not_reconcile_or_has_no_opening_amount_is_refused():
    off = [*BASE_ROWS[:-1], row("remaining", 248.0, date(2025, 6, 30), program="2023-01", accession=Q2)]
    with pytest.raises(ValueError, match="does not reconcile"):
        authorization.load(frame(*off), synthetic_history(), ALL)  # 248 against 250, rounding 1.2
    with pytest.raises(ValueError, match="no cited remaining repurchase authorization at 2024-12-31"):
        authorization.load(frame(*BASE_ROWS[1:]), synthetic_history(), ALL)
    with pytest.raises(ValueError, match="no program purchases to the same date"):
        authorization.load(frame(*BASE_ROWS[:3], BASE_ROWS[3]).drop(index=1), synthetic_history(), ALL)


def test_the_engine_follows_the_plan_and_every_check_passes():
    # The known-answer set (program 30, offset 0) under the bridge: FY2025 buys back the known 50 + 20.
    history, debt = synthetic_history(), schedule()
    auth = authorization.load(frame(*BASE_ROWS), history, ALL)
    aset = _with_scenario(assumption_set(horizon=2), "mechanical")
    m = engine.project(history, aset, debt, authorization=auth)
    assert m.cash_flow.loc["buybacks"].tolist() == pytest.approx([-(50 + 20), -30.0])
    assert m.buybacks.loc["program", 2025] == 50.0 and m.buybacks.columns.tolist() == [2025, 2026]
    assert (m.checks.status == "pass").all()
    plain = engine.project(history, aset, debt)  # no bridge: the assumed amounts, uncapped
    assert plain.cash_flow.loc["buybacks"].tolist() == [-30.0, -30.0] and plain.buybacks is None
    assert plain.input_hash != m.input_hash
    with pytest.raises(ValueError, match="authorization bridge is for CIK"):
        engine.project(history, aset, debt, authorization=authorization.Authorization(
            **{**auth.__dict__, "cik": 1}))  # fmt: skip


def _sequence_rows(approved: date, accession: str) -> pd.DataFrame:
    """An old program with 100 left, a new 300 approved on `approved`, and 120 of program purchases by June."""
    return frame(
        row("remaining", 100.0, date(2024, 12, 31), program="2024-03"),
        row("authorized", 300.0, approved, program=f"{approved:%Y-%m}", accession=accession, rounding=1_000_000,
            precision="month"),
        row("program_purchases", 120.0, date(2025, 6, 30), FY, accession=Q2),
        row("offset_purchases", 0.0, date(2025, 6, 30), FY, accession=Q2),
    )  # fmt: skip


def test_an_authorization_funds_only_purchases_after_its_approval_end_to_end():
    """N2 and N7 (D-043). Approved in August, the new program cannot have covered the 120 bought by June,
    which exceed the old program's 100: refused. Approved in May, it covers the other 20, the run goes
    ahead, and the revolver draws exactly the 90 by which the known purchases exceed the assumed 30
    (90 / AVERAGE on average balances, the benchmark's convention)."""
    history, debt = synthetic_history(), schedule()
    with pytest.raises(ValueError, match=r"120\.0 \$m through 2025-06-30 exceed the 100\.0 \$m of programs approved by "
                       r"then: a later authorization cannot cover earlier purchases \(N2\)"):  # fmt: skip
        authorization.load(_sequence_rows(date(2025, 8, 31), Q3), history, ALL)
    auth = authorization.load(_sequence_rows(date(2025, 5, 31), Q1), history, ALL)
    aset = _with_scenario(assumption_set(horizon=2), "mechanical")  # program 30, offset 0
    capped, plain = _runs(history, aset, debt, auth)
    # FY2025: the known 120 uses the old 100, then 20 of the new 300; FY2026's 30 comes from the new one.
    assert capped.buybacks.loc["remaining 2024-03"].tolist() == [0.0, 0.0]
    assert capped.buybacks.loc["remaining 2025-05"].tolist() == pytest.approx([280.0, 250.0])
    assert capped.cash_flow.loc["buybacks"].tolist() == pytest.approx([-120.0, -30.0])
    assert capped.valve.loc["draw", 2025] - plain.valve.loc["draw", 2025] == pytest.approx(90.0)
    capped_avg, plain_avg = _runs(history, aset, debt, auth, "average")
    assert capped_avg.valve.loc["draw", 2025] - plain_avg.valve.loc["draw", 2025] == pytest.approx(90.0 / AVERAGE)
    assert (capped.checks.status == "pass").all() and (capped_avg.checks.status == "pass").all()


def test_an_assumed_authorization_is_used_last_and_never_for_known_purchases():
    rows = frame(
        row("remaining", 100.0, date(2024, 12, 31), program="2024-03"),
        row("program_purchases", 80.0, date(2025, 6, 30), FY, accession=Q2),
        row("offset_purchases", 0.0, date(2025, 6, 30), FY, accession=Q2),
    )  # fmt: skip
    auth = authorization.load(rows, synthetic_history(), ALL)
    aset = assumption_set(horizon=2, buybacks_program=150.0, buyback_new_authorization=[100.0, 0.0])
    plan = authorization.plan(auth, _with_scenario(aset, "mechanical"))
    # FY2025: the known 80 from the cited program (20 left); the implied 70 takes those 20, then 50 of the
    # assumed 100. FY2026: the last 50, and 100 is cut.
    assert plan.loc["remaining 2024-03"].tolist() == pytest.approx([0.0, 0.0])
    assert plan.loc["remaining assumed FY2025"].tolist() == pytest.approx([50.0, 0.0])
    assert plan.loc["program"].tolist() == pytest.approx([150.0, 50.0])
    assert plan.loc["program_cut"].tolist() == pytest.approx([0.0, 100.0])
    # 150 bought by June would exceed the cited 100; no assumed authorization can cover it (N2).
    more = frame(*rows.to_dict("records")[:1], row("program_purchases", 150.0, date(2025, 6, 30), FY, accession=Q2),
                 rows.to_dict("records")[2])  # fmt: skip
    with pytest.raises(ValueError, match="cannot cover earlier purchases"):
        authorization.load(more, synthetic_history(), ALL)


def test_known_purchases_floor_every_forecast_year_they_are_disclosed_for():
    """N3 (D-043): year-to-date purchases of FY2026, the second forecast year, floor FY2026."""
    fy26 = date(2026, 1, 1)
    rows = [row("remaining", 500.0, date(2024, 12, 31), program="2023-01"),
            row("program_purchases", 120.0, date(2026, 6, 30), fy26, accession=Q3),
            row("offset_purchases", 30.0, date(2026, 6, 30), fy26, accession=Q3)]  # fmt: skip
    auth = authorization.load(frame(*rows), synthetic_history(), ALL)
    assert auth.known == (authorization.Known(2, 120.0, 30.0, date(2026, 6, 30), 0.1, Q3),)
    aset = assumption_set(horizon=3, buybacks_program=100.0, buybacks_offset=10.0)
    plan = authorization.plan(auth, _with_scenario(aset, "mechanical"))
    assert plan.loc["program"].tolist() == pytest.approx([100.0, 120.0, 100.0])
    assert plan.loc["offset"].tolist() == pytest.approx([10.0, 30.0, 10.0])
    assert plan.loc["program_implied"].tolist() == pytest.approx([100.0, 0.0, 100.0])
    assert plan.loc["offset_implied"].tolist() == pytest.approx([10.0, 0.0, 10.0])
    assert plan.loc["budget_close"].tolist() == pytest.approx([400.0, 280.0, 180.0])
    with pytest.raises(ValueError, match=r"FY2026: the set assumes program 110\.0 and offset 30\.0 \$m, below the "
                       "purchases already disclosed through 2026-06-30"):  # fmt: skip
        authorization.plan(auth, assumption_set(horizon=2, buybacks_program=[100.0, 110.0], buybacks_offset=30.0))
    # Forecast FY2025 purchases that leave less than FY2026's known purchases contradict the disclosure.
    tight = authorization.load(frame(row("remaining", 200.0, date(2024, 12, 31), program="2023-01"), *rows[1:]),
                               synthetic_history(), ALL)  # fmt: skip
    with pytest.raises(ValueError, match=r"FY2026: known program purchases of 120\.0 \$m through 2026-06-30 exceed "
                       r"the 50\.0 \$m left"):  # fmt: skip
        authorization.plan(tight, _with_scenario(assumption_set(horizon=2, buybacks_program=150.0), "mechanical"))


def test_a_floor_is_borrowed_at_the_year_end_under_both_interest_conventions():
    """N7 (D-043), end to end: the known FY2025 purchases (program 50, offset 20) lift the assumed 30 by
    40. Cash stays at the minimum and the revolver funds the 40 at the year end: exactly 40 more under the
    model's opening balances, and 40 / AVERAGE more in the average-balance benchmark, whose interest on
    the extra draw is borrowed too. FY2026's purchases equal the uncapped run's, so the revolver ends
    FY2026 higher by the 40 plus a year's interest on it after tax. The gate compares the bridged runs."""
    history, debt = synthetic_history(), schedule()
    auth = authorization.load(frame(*BASE_ROWS), history, ALL)
    aset = _with_scenario(assumption_set(horizon=2), "mechanical")
    capped, plain = _runs(history, aset, debt, auth)
    lift = (capped.cash_flow.loc["buybacks"] - plain.cash_flow.loc["buybacks"]).tolist()
    assert lift == pytest.approx([-40.0, 0.0])
    assert capped.balance_sheet.loc["cash"].tolist() == pytest.approx(plain.balance_sheet.loc["cash"].tolist())
    assert capped.valve.loc["draw", 2025] - plain.valve.loc["draw", 2025] == pytest.approx(40.0)
    closing = capped.valve.loc["revolver_closing", 2026] - plain.valve.loc["revolver_closing", 2026]
    assert closing == pytest.approx(40.0 * (1 + RATE * AFTER_TAX))
    capped_avg, plain_avg = _runs(history, aset, debt, auth, "average")
    assert capped_avg.cash_flow.loc["buybacks"].tolist() == capped.cash_flow.loc["buybacks"].tolist()
    assert capped_avg.valve.loc["draw", 2025] - plain_avg.valve.loc["draw", 2025] == pytest.approx(40.0 / AVERAGE)
    table = benchmark.compare(history, aset, debt, capped, authorization=auth).set_index("conclusion")
    assert table.loc["min_liquidity", "model"] == pytest.approx(benchmark.conclusions(capped)["min_liquidity"])
    assert table.loc["min_liquidity", "benchmark"] == pytest.approx(benchmark.conclusions(capped_avg)["min_liquidity"])
    assert table.loc["min_liquidity", "benchmark"] != pytest.approx(benchmark.conclusions(plain_avg)["min_liquidity"])
    assert (capped.checks.status == "pass").all() and (capped_avg.checks.status == "pass").all()


def _net_cash(m, year):
    return m.balance_sheet.loc["cash", year] - m.valve.loc["revolver_closing", year]


def test_a_binding_cap_repays_the_revolver_by_the_cut():
    """N7: one program with 100 left and program purchases of 60 a year: FY2026 is cut by 20 and FY2027 by
    60. FY2026's revolver ends exactly 20 lower (20 / AVERAGE on average balances). By FY2027, cash less
    revolver draws is higher by the 80 cut plus FY2027's interest saved on the 20, after tax."""
    history, debt = synthetic_history(), schedule()
    auth = authorization.load(frame(row("remaining", 100.0, date(2024, 12, 31), program="2023-01")), history, ALL)
    aset = _with_scenario(assumption_set(horizon=3, buybacks_program=60.0), "mechanical")
    capped, plain = _runs(history, aset, debt, auth)
    assert capped.buybacks.loc["program_cut"].tolist() == pytest.approx([0.0, 20.0, 60.0])
    closing = capped.valve.loc["revolver_closing"] - plain.valve.loc["revolver_closing"]
    assert closing[2025] == pytest.approx(0.0, abs=1e-9) and closing[2026] == pytest.approx(-20.0)
    assert _net_cash(capped, 2027) - _net_cash(plain, 2027) == pytest.approx(80.0 + RATE * 20.0 * AFTER_TAX)
    capped_avg, plain_avg = _runs(history, aset, debt, auth, "average")
    closing_avg = plain_avg.valve.loc["revolver_closing", 2026] - capped_avg.valve.loc["revolver_closing", 2026]
    assert closing_avg == pytest.approx(20.0 / AVERAGE)
    assert (capped.checks.status == "pass").all() and (capped_avg.checks.status == "pass").all()


def test_the_plan_keeps_its_invariants_over_generated_bridges():
    """500 seeded bridges and sets. Mechanical: purchases are never below the floors or above the budget, a
    cut happens only when the budget is used up, the budget rolls forward, known plus implied purchases
    make each year's, and the programs' balances add up to the budget. The same values as an
    explicit set are refused exactly when the mechanical plan had to cut or lift them, and otherwise give
    the same plan. Every fifth case also runs the engine, whose checks all pass."""
    rng = random.Random("aegis-m2-buybacks")
    history, debt = direct_history(), schedule()
    cuts = lifts = refusals = 0
    for case in range(500):
        base = rng.choice((0.0, round(rng.uniform(0, 600), 1)))
        rows = [row("remaining", base, date(2024, 12, 31), program="2023-01")]
        added_in, eligible = {}, base  # eligible: what may cover the purchases known by June (N2)
        if rng.random() < 0.5:
            t = rng.randint(1, 5)
            added_in[t] = round(rng.uniform(0, 400), 1)
            approved = date(2024 + t, rng.randint(1, 12), 28)
            rows.append(row("authorized", added_in[t], approved, program=f"{approved:%Y-%m}", rounding=1_000_000,
                            precision="month"))  # fmt: skip
            eligible += added_in[t] if approved <= date(2025, 6, 30) else 0.0
        known_p = known_o = 0.0
        if rng.random() < 0.6:
            known_p = round(rng.uniform(0, eligible), 1)
            known_o = round(rng.uniform(0, 100), 1)
            rows += [row("program_purchases", known_p, date(2025, 6, 30), FY),
                     row("offset_purchases", known_o, date(2025, 6, 30), FY)]  # fmt: skip
        auth = authorization.load(frame(*rows), history, {K})
        values = {"buybacks_program": [rng.uniform(0, 300) for _ in range(5)],
                  "buybacks_offset": [rng.uniform(0, 50) for _ in range(5)],
                  "buyback_new_authorization": [rng.choice((0.0, rng.uniform(0, 100))) for _ in range(5)]}  # fmt: skip
        aset = assumption_set(horizon=5, **values)
        plan = authorization.plan(auth, _with_scenario(aset, "mechanical"))
        news = values["buyback_new_authorization"]
        budget = base
        for t in range(1, 6):
            p = plan[t]
            floor_p, floor_o = (known_p, known_o) if t == 1 else (0.0, 0.0)
            assert p.budget_open == pytest.approx(budget + added_in.get(t, 0.0) + news[t - 1])
            assert p.program >= floor_p - 1e-9 and p.offset == max(values["buybacks_offset"][t - 1], floor_o)
            assert p.program + p.program_cut == pytest.approx(max(values["buybacks_program"][t - 1], floor_p))
            assert p.program_cut >= 0 and p.budget_close >= -1e-9
            assert p.program_cut == 0 or p.budget_close == pytest.approx(0.0, abs=1e-9)
            assert p.budget_close == pytest.approx(p.budget_open - p.program)
            assert p.program == pytest.approx(p.program_known + p.program_implied)
            assert p.offset == pytest.approx(p.offset_known + p.offset_implied)
            remaining = p[[i for i in p.index if i.startswith(authorization.REMAINING)]].dropna()
            assert remaining.sum() == pytest.approx(p.budget_close, abs=1e-6) and (remaining >= -1e-9).all()
            budget = p.budget_close
        assert plan.loc["program"].sum() <= base + sum(added_in.values()) + sum(news) + 1e-6
        cut = (plan.loc["program_cut"] > 1e-9).any()
        lifted = values["buybacks_program"][0] < known_p or values["buybacks_offset"][0] < known_o
        cuts, lifts = cuts + cut, lifts + lifted
        try:
            explicit = authorization.plan(auth, aset)
        except ValueError:
            refusals += 1
            assert cut or lifted
        else:
            assert not (cut or lifted)
            pd.testing.assert_frame_equal(explicit, plan)
        if case % 5 == 0:
            m = engine.project(history, _with_scenario(aset, "mechanical"), debt, authorization=auth)
            assert (m.checks.status == "pass").all(), m.checks[m.checks.status != "pass"]
            assert m.cash_flow.loc["buybacks"].tolist() == pytest.approx(
                (-(plan.loc["program"] + plan.loc["offset"])).tolist())  # fmt: skip
    assert cuts > 50 and lifts > 50 and 0 < refusals < 500  # every path is common


# Boundaries the one-off mutation run left untested (D-044, O6 as amended by Codex): each refusal threshold holds
# exactly at its $1 tolerance, the cover check allows both printed roundings, amounts of $1 or less are within
# rounding, and a program approved on the cut-off date may cover purchases made by then.
TOL = authorization.TOL


def _auth(*programs, known=()):
    return authorization.Authorization(CIK, date(2024, 12, 31), "10-K", programs, known, {}, {}, {}, "", pd.DataFrame())


def _old(amount=100.0, rounding=0.0):
    return authorization.Program("2023-01", amount, rounding, None, 1, K)


def _set(**values):
    return assumption_set(horizon=1, **({"buybacks_program": 0.0, "buybacks_offset": 0.0} | values))


def test_each_refusal_threshold_holds_exactly_at_its_tolerance():
    # An explicit set may assume up to $1 less than a disclosed purchase, program or offset, not one step more.
    auth = _auth(_old(), known=(authorization.Known(1, 50.0, 20.0, date(2025, 6, 30), 0.0, Q2),))
    authorization.plan(auth, _set(buybacks_program=50.0 - TOL, buybacks_offset=20.0))
    authorization.plan(auth, _set(buybacks_program=50.0, buybacks_offset=20.0 - TOL))
    for values in ({"buybacks_program": math.nextafter(50.0 - TOL, 0.0), "buybacks_offset": 20.0},
                   {"buybacks_program": 50.0, "buybacks_offset": math.nextafter(20.0 - TOL, 0.0)}):  # fmt: skip
        with pytest.raises(ValueError, match="below the purchases already disclosed"):
            authorization.plan(auth, _set(**values))
    # Program purchases may exceed what is left by $1, not one step more.
    authorization.plan(_auth(_old()), _set(buybacks_program=100.0 + TOL))
    with pytest.raises(ValueError, match="the authorizations allow"):
        authorization.plan(_auth(_old()), _set(buybacks_program=math.nextafter(100.0 + TOL, math.inf)))


def test_known_purchases_may_exceed_the_cover_by_both_printed_roundings_and_the_tolerance():
    # 100 left, printed to 0.25; the purchases printed to 0.5: up to 100 + 0.5 + 0.25 + $1 is covered.
    edge = 100.0 + 0.5 + 0.25 + TOL
    for known_p in (edge, math.nextafter(edge, math.inf)):
        auth = _auth(_old(rounding=0.25), known=(authorization.Known(1, known_p, 0.0, date(2025, 6, 30), 0.5, Q2),))
        if known_p == edge:
            assert authorization.plan(auth, _set(buybacks_program=known_p)).loc["budget_close"].tolist() == [0.0]
        else:
            with pytest.raises(ValueError, match=r"exceed the 100\.0 \$m left"):
                authorization.plan(auth, _set(buybacks_program=known_p))


def test_amounts_of_a_dollar_or_less_are_within_rounding():
    # Known program purchases of $1 use no authorization, and an assumed new authorization of $1 adds no program
    # and, under one cutoff (Guohuan's O10, D-056), no authorization_added either, so the plan rolls forward exactly.
    known = authorization.Known(1, TOL, 0.0, date(2025, 6, 30), 0.0, Q2)
    plan = authorization.plan(_auth(_old(), known=(known,)), _set(buybacks_program=TOL, buyback_new_authorization=TOL))
    assert plan.loc["budget_open"].tolist() == [100.0] and plan.loc["budget_close"].tolist() == [100.0]
    assert plan.loc["authorization_added"].tolist() == [0.0]
    assert list(plan.index[len(authorization.PLAN_LINES) :]) == [authorization.REMAINING + "2023-01"]
    # The next amount above $1 opens a program and is added, in the row and in the budget alike.
    above = math.nextafter(TOL, math.inf)
    plan = authorization.plan(_auth(_old()), _set(buybacks_program=0.0, buyback_new_authorization=above))
    assert plan.loc["authorization_added"].tolist() == [above] and plan.loc["budget_open"].tolist() == [100.0 + above]
    assert list(plan.index[len(authorization.PLAN_LINES) :])[-1].startswith(authorization.REMAINING + "assumed FY")


def test_a_program_approved_on_the_cut_off_date_covers_purchases_made_by_then():
    through = date(2025, 6, 30)
    known = authorization.Known(1, 80.0, 0.0, through, 0.0, Q2)
    new = authorization.Program("2025-06", 100.0, 0.0, through, 1, Q2)
    plan = authorization.plan(_auth(_old(10.0), new, known=(known,)), _set(buybacks_program=80.0))
    assert plan.loc["budget_close"].tolist() == [30.0]  # 10 from the old program, 70 from the new one
    late = replace(new, approved=through + timedelta(days=1))
    with pytest.raises(ValueError, match="a later authorization cannot cover earlier purchases"):
        authorization.plan(_auth(_old(10.0), late, known=(known,)), _set(buybacks_program=80.0))
