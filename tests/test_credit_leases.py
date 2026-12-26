"""Operating lease inputs for the lease-adjusted credit metrics (M3 increment 2, slice 2b; Codex HH, D-069)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from aegis.credit import leases as cl
from aegis.credit import metrics as cm
from aegis.model import history as hist
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / cl.INPUTS
POLICY = ROOT / cm.POLICY
CIK = 1
END = date(2025, 12, 31)
START = date(2025, 1, 1)
CUTOFF = date(2026, 3, 2)

# A synthetic year in $, in whole thousands as filed (so the tie-out tolerance is $1,500): operating 10.123 + 89.877
# = 100 $m, cost 12; finance 2.345 + 17.655 = 20 inside a debt note total of 500 that equals the statements' current
# portion (50.123) plus long-term debt (449.877).
BASE = {"OperatingLeaseLiabilityCurrent": 10_123_000, "OperatingLeaseLiabilityNoncurrent": 89_877_000,
        "OperatingLeaseLiability": 100_000_000, "FinanceLeaseLiabilityCurrent": 2_345_000,
        "FinanceLeaseLiabilityNoncurrent": 17_655_000, "FinanceLeaseLiability": 20_000_000,
        "DebtAndCapitalLeaseObligations": 500_000_000}  # fmt: skip


def history(current_ltd: float = 50.123, long_term_debt: float = 449.877, income_filing: str = "A1") -> hist.History:
    values = {("operating_income", 2025): 200.0, ("d_and_a", 2025): 40.0, ("short_term_debt", 2025): 0.0,
              ("current_ltd", 2025): current_ltd, ("long_term_debt", 2025): long_term_debt, ("cash", 2025): 80.0,
              ("interest_net", 2025): -20.0, ("cfo", 2025): 150.0, ("capex", 2025): -50.0}  # fmt: skip
    return hist.History(CIK, CUTOFF, f"as_of:{CUTOFF}", (2025,), values, {2025: END},
                        {("BS", 2025): "A1", ("IS", 2025): income_filing, ("CF", 2025): income_filing})  # fmt: skip


def store(balances: dict[str, float | None] | None = None, costs: dict[str, float] | None = None,
          filings: tuple[tuple[str, str], ...] = (("A1", "2026-02-10 21:30:00"),)):  # fmt: skip
    """A store with 10-K filings (accession, acceptance time in UTC), balances in A1 and costs by filing."""
    con = db.connect()
    for accession, accepted in filings:
        con.execute("INSERT INTO filing VALUES (?, ?, '10-K', ?, 2025, 'FY')", [accession, CIK, accepted[:10]])
        con.execute("INSERT INTO filing_acceptance VALUES (?, ?, '10-K', ?, ?, 's')",
                    [accession, CIK, accepted[:10], accepted])  # fmt: skip
    rows = [("A1", c, None, v) for c, v in {**BASE, **(balances or {})}.items() if v is not None]
    rows += [(a, "OperatingLeaseCost", START, v) for a, v in (costs if costs is not None else {"A1": 12e6}).items()]
    for i, (accession, concept, start, value) in enumerate(rows):
        con.execute("INSERT INTO fact VALUES (?, ?, 'us-gaap', ?, 'USD', ?, ?, ?, ?, '10-K', ?, 2025, 'FY', NULL, 's')",
                    [f"f{i}", CIK, concept, value, start, END, accession, "2026-02-10"])  # fmt: skip
    return con


def one(con, h=None) -> cl.LeaseYear:
    (year,) = cl.lease_years(con, h or history(), INPUTS)
    return year


def metrics(con, h=None) -> dict[str, cm.MetricValue]:
    h = h or history()
    comp = cm.history_components(h, 2025)
    comp |= cm.lease_components(comp, one(con, h))
    return {m.metric_id: m for m in cm.ratios(comp, cm.read_policy(POLICY), cm.HISTORY, 2025)}


def test_the_committed_map_names_every_input_with_a_cited_source():
    defs = cl.read_inputs(INPUTS)
    assert tuple(defs) == cl.NAMES and all(d.source and d.caption for ds in defs.values() for d in ds)
    assert [d.concept for d in defs["debt_note_total"]] == ["DebtAndCapitalLeaseObligations", "LongTermDebt"]


@pytest.mark.parametrize(("edit", "message"), [
    (lambda rows: [*rows, "op_lease_x,1,X,c,s"], "unknown input"),
    (lambda rows: [r for r in rows if not r.startswith("op_lease_cost,")], "no concept for op_lease_cost"),
    (lambda rows: [*rows, "op_lease_cost,1,Y,c,s"], "listed twice at priority 1"),
    (lambda rows: [*rows, "op_lease_cost,2,Y,c,"], "needs a concept, a caption and a source"),
])  # fmt: skip
def test_the_map_refuses_bad_rows(tmp_path, edit, message):
    header, *rows = INPUTS.read_text().splitlines()
    p = tmp_path / "m.csv"
    p.write_text("\n".join([header, *edit(rows)]) + "\n")
    with pytest.raises(ValueError, match=message):
        cl.read_inputs(p)


def test_lease_inputs_and_lease_adjusted_ratios_by_hand():
    year = one(store())
    assert (year.op_lease_liability, year.op_lease_cost, year.notes) == (100.0, 12.0, ())
    assert [(c.name, c.status) for c in year.checks] == [("operating_total", "pass"), ("finance_parts", "pass"),
                                                         ("debt_note", "pass"), ("finance_within", "pass")]  # fmt: skip
    r = metrics(store())
    # EBITDA 240 + 12 = 252; debt 500 + 100 = 600; net 520; net interest 20 + 12 = 32; CFO 150; FCF 100.
    assert r["lease_debt_to_ebitdar"].value == pytest.approx(600 / 252)
    assert r["lease_net_debt_to_ebitdar"].value == pytest.approx(520 / 252)
    assert r["ebitdar_to_interest_and_lease_cost"].value == pytest.approx(252 / 32)
    assert r["cfo_to_lease_debt"].value == pytest.approx(150 / 600)
    assert r["fcf_to_lease_debt"].value == pytest.approx(100 / 600)
    assert r["debt_to_ebitda"].value == pytest.approx(500 / 240)  # the reported basis is unchanged


def test_operating_parts_that_do_not_reconcile_leave_only_the_debt_ratios_unavailable():
    con = store({"OperatingLeaseLiability": 100_100_000})
    year = one(con)
    assert year.checks[0].status == "fail" and year.op_lease_liability is None and "do not reconcile" in year.notes[0]
    r = metrics(store({"OperatingLeaseLiability": 100_100_000}))
    for mid in ("lease_debt_to_ebitdar", "lease_net_debt_to_ebitdar", "cfo_to_lease_debt", "fcf_to_lease_debt"):
        assert (r[mid].value, r[mid].note) == (None, cm.NOT_AVAILABLE)
    assert r["ebitdar_to_interest_and_lease_cost"].value == pytest.approx(252 / 32)


def test_an_untagged_operating_total_is_not_a_failure():
    year = one(store({"OperatingLeaseLiability": None}))
    assert year.checks[0].status == "not tagged" and year.op_lease_liability == 100.0


@pytest.mark.parametrize(("balances", "check", "status"), [
    ({"FinanceLeaseLiability": 20_100_000}, "finance_parts", "fail"),
    ({"FinanceLeaseLiability": None}, "finance_parts", "not tagged"),
    ({"DebtAndCapitalLeaseObligations": 500_100_000}, "debt_note", "fail"),
    ({"DebtAndCapitalLeaseObligations": None}, "debt_note", "not tagged"),
    ({"FinanceLeaseLiabilityNoncurrent": 597_655_000, "FinanceLeaseLiability": 600_000_000}, "finance_within", "fail"),
])  # fmt: skip
def test_finance_leases_not_shown_inside_reported_debt_leave_lease_debt_unavailable(balances, check, status):
    year = one(store(balances))
    assert {c.name: c.status for c in year.checks}[check] == status
    assert not year.finance_in_debt and year.op_lease_liability is None and "not shown" in year.notes[0]
    assert year.op_lease_cost == 12.0


def test_the_debt_note_total_falls_back_to_its_second_concept():
    year = one(store({"DebtAndCapitalLeaseObligations": None, "LongTermDebt": 500_000_000}))
    assert year.finance_in_debt and year.op_lease_liability == 100.0


def test_a_netted_current_portion_passes_the_total_bound():
    # Hershey's FY2021 shape (HH8): the finance lease current part (3) exceeds a current portion (2.5) netted by debt
    # carrying adjustments, while the total sits inside current portion + long-term debt.
    h = history(current_ltd=2.5, long_term_debt=497.5)
    year = one(store({"FinanceLeaseLiabilityCurrent": 3e6, "FinanceLeaseLiabilityNoncurrent": 17e6}), h)
    assert year.finance_in_debt and year.op_lease_liability == 100.0


def test_the_cost_falls_back_to_the_latest_annual_filing_available_at_the_cutoff():
    filings = (("A0", "2024-02-10 21:30:00"), ("A1", "2025-02-10 21:30:00"), ("A2", "2026-02-10 21:30:00"),
               ("A3", "2026-03-03 21:30:00"))  # A3 is accepted after the close of the cutoff  # fmt: skip
    con = store(costs={"A0": 10e6, "A1": 11e6, "A3": 99e6}, filings=filings)
    year = one(con, history(income_filing="A2"))
    assert (year.op_lease_cost, year.cost_filing) == (11.0, "A1")
    assert year.notes == ("FY2025: operating lease cost from A1 (the income statement's filing A2 does not report it)",)


def test_the_cost_comes_from_the_income_statements_filing_first():
    filings = (("A1", "2025-02-10 21:30:00"), ("A2", "2026-02-10 21:30:00"))
    year = one(store(costs={"A1": 11e6, "A2": 12.5e6}, filings=filings), history(income_filing="A2"))
    assert (year.op_lease_cost, year.cost_filing, year.notes) == (12.5, "A2", ())  # not the balance sheet's A1


def test_a_missing_cost_leaves_only_the_ebitdar_ratios_unavailable():
    year = one(store(costs={}))
    assert year.op_lease_cost is None and "not reported in any annual filing" in year.notes[0]
    r = metrics(store(costs={}))
    for mid in ("lease_debt_to_ebitdar", "lease_net_debt_to_ebitdar", "ebitdar_to_interest_and_lease_cost"):
        assert r[mid].note == cm.NOT_AVAILABLE
    assert r["cfo_to_lease_debt"].value == pytest.approx(150 / 600)


def test_conflicting_values_in_one_filing_are_refused():
    con = store()
    con.execute("INSERT INTO fact VALUES ('dup', ?, 'us-gaap', 'OperatingLeaseLiabilityCurrent', 'USD', 11000000, "
                "NULL, ?, 'A1', '10-K', '2026-02-10', 2025, 'FY', 'x', 's')", [CIK, END])  # fmt: skip
    with pytest.raises(ValueError, match="different values"):
        one(con)


def load_hsy(con):
    """Hershey's trimmed companyfacts and submissions, then the lease facts of every 10-K from FY2019."""
    db.load_companyfacts(con, ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json")
    db.load_submissions(con, ROOT / "tests/fixtures/hsy_submissions_trimmed.json")
    db.load_overrides(con, ROOT / "data/curated/overrides.csv")
    data = json.loads((ROOT / "tests/fixtures/hsy_lease_facts.json").read_text())
    con.executemany("INSERT OR IGNORE INTO filing VALUES (?, ?, ?, ?, ?, ?)", data["filings"])
    con.executemany("INSERT OR IGNORE INTO filing_acceptance VALUES (?, ?, ?, ?, ?, ?)", data["acceptance"])
    con.executemany("INSERT OR IGNORE INTO fact VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", data["facts"])
    return con


@pytest.fixture(scope="module")
def hsy():
    con = load_hsy(db.connect())
    yield con
    con.close()


def hsy_years(con, as_of=date(2026, 11, 28)) -> dict[int, cl.LeaseYear]:
    h = hist.load_history(con, 47111, as_of, ROOT / hist.WINDOWS)
    return {y.fiscal_year: y for y in cl.lease_years(con, h, INPUTS)}


def test_hersheys_lease_inputs_match_the_printed_10ks(hsy):
    years = hsy_years(hsy)
    assert sorted(years) == list(range(2019, 2026)) and all(y.finance_in_debt for y in years.values())
    # Printed, $ thousands: FY2025 10-K pages 73-74 (operating 49,583 + 285,925; cost 62,033) and the 2024 columns.
    assert (years[2025].op_lease_liability, years[2025].op_lease_cost) == pytest.approx((335.508, 62.033))
    assert (years[2024].op_lease_liability, years[2024].op_lease_cost) == pytest.approx((345.403, 53.141))
    assert years[2025].checks[0].status == "pass"  # the maturity table's total 335,508 ties
    # FY2021 (HH8): finance current 3,564 exceeds the netted current portion 2,844; the total bound holds.
    assert {c.name: c.status for c in years[2021].checks}["finance_within"] == "pass"
    assert years[2021].op_lease_liability == pytest.approx(36.292 + 310.899)
    # FY2019's cost is not in its income statement's filing (the FY2021 10-K); the FY2020 10-K reports it.
    assert (years[2019].op_lease_cost, years[2019].cost_filing) == (pytest.approx(42.58), "0000047111-21-000007")


def test_hersheys_fy2025_lease_adjusted_ratios_equal_the_printed_10k(hsy):
    result = cm.history(hsy, 47111, date(2026, 11, 28), cm.read_policy(POLICY), ROOT / hist.WINDOWS, INPUTS)
    rows, years = result.metrics, result.leases
    r = {(m.metric_id, m.fiscal_year): m.value for m in rows}
    ebitdar, debt = 1_441_528 + 503_701 + 62_033, 218_546 + 503_327 + 4_681_194 + 49_583 + 285_925
    assert r[("lease_debt_to_ebitdar", 2025)] == pytest.approx(debt / ebitdar)
    assert r[("lease_net_debt_to_ebitdar", 2025)] == pytest.approx((debt - 925_859) / ebitdar)
    assert r[("ebitdar_to_interest_and_lease_cost", 2025)] == pytest.approx(ebitdar / (190_206 + 62_033))
    assert r[("cfo_to_lease_debt", 2025)] == pytest.approx(2_277_367 / debt)
    assert round(r[("lease_debt_to_ebitdar", 2025)], 2) == 2.86 and len(years) == 7


def test_hersheys_lease_inputs_are_point_in_time(hsy):
    years = hsy_years(hsy, date(2026, 2, 17))  # the FY2025 10-K was accepted after this close
    assert 2025 not in years
    assert years[2024].balance_filing == "0000047111-25-000014" and years[2024].cost_filing == "0000047111-25-000014"
    assert all(y.cost_filing != "0001628280-26-008586" for y in years.values())
