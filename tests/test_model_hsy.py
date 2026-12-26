"""M2 on the committed Hershey fixture: point-in-time history, the cited debt schedule, and a mechanical
projection (labelled: not a base case, not approved under H5)."""

import csv
import dataclasses
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from aegis import buybacks, cli, debt
from aegis.model import amortization, authorization, benchmark, drivers, engine, organic, schedules, sensitivity
from aegis.model import assumptions as asm
from aegis.model.history import load_history, read_windows
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json"
SUBMISSIONS = ROOT / "tests/fixtures/hsy_submissions_trimmed.json"
OVERRIDES = ROOT / "data/curated/overrides.csv"
DEBT = ROOT / "data/curated/debt_instruments.csv"
BUYBACKS = ROOT / "data/curated/buyback_authorizations.csv"
EVENTS = ROOT / "data/curated/perimeter_events.csv"
CONTRIBUTIONS = ROOT / "data/curated/acquisition_contributions.csv"
WINDOWS = ROOT / "data/curated/history_windows.csv"
GOLDEN = ROOT / "tests/golden"
DRAFTS = ROOT / "configs/assumptions"  # the H5 drafts (D-058)
HSY = 47111
BEFORE = date(2026, 2, 17)  # the FY2025 10-K was accepted at 16:20:15 ET, after this close
AFTER = date(2026, 2, 18)
NOV = date(2026, 11, 28)  # all three 2026 10-Qs accepted
FY2025_10K = "0001628280-26-008586"
FY2024_10K = "0000047111-25-000014"
Q1_10Q, Q2_10Q, Q3_10Q = "0001628280-26-028682", "0001628280-26-050900", "0001628280-26-068136"  # 2026 10-Qs
# The mechanical set's placeholders, sorted as the set stores them.
PENDING = ("bank_rollover_share", "buyback_new_authorization", "cash_rate", "cp_rollover_after_expiry",
           "impairment_goodwill", "impairment_intangibles", "impairment_ppe", "loss_tax_benefit_rate",
           "refinance_share", "refinance_tenor_years", "revolver_refinance_share")  # fmt: skip


def connect():
    con = db.connect()
    db.load_companyfacts(con, FIXTURE)
    db.load_submissions(con, SUBMISSIONS)
    db.load_overrides(con, OVERRIDES)
    return con


@pytest.fixture(scope="module")
def hsy():
    con = connect()
    yield con
    con.close()


@pytest.fixture(scope="module")
def authorized(hsy):
    """The repurchase bridge as of AFTER: only the FY2025 10-K is available (L5)."""
    return authorization.load(buybacks.read_authorizations(BUYBACKS), load_history(hsy, HSY, AFTER), {FY2025_10K})


@pytest.fixture(scope="module")
def model_nov(hsy):
    """The mechanical run as of 2026-11-28, with the bridge dated by each filing's acceptance (L5)."""
    history = load_history(hsy, HSY, NOV)
    rows = buybacks.read_authorizations(BUYBACKS)
    auth = authorization.load(rows, history, cli._usable_accessions(hsy, rows.accession, NOV))
    growth = organic.load(hsy, history, EVENTS, CONTRIBUTIONS)
    aset = drivers.mechanical_set(history, amortization=amortization.load(hsy, history), organic=growth,
                                  repurchases=auth)  # fmt: skip
    schedule = schedules.from_instruments(debt.read_instruments(DEBT), history)
    return history, aset, schedule, engine.project(history, aset, schedule, authorization=auth), auth


@pytest.fixture(scope="module")
def model(hsy, authorized):
    history = load_history(hsy, HSY, AFTER)
    growth = organic.load(hsy, history, EVENTS, CONTRIBUTIONS)
    aset = drivers.mechanical_set(history, amortization=amortization.load(hsy, history), organic=growth,
                                  repurchases=authorized)  # fmt: skip
    schedule = schedules.from_instruments(debt.read_instruments(DEBT), history)
    return history, aset, schedule, engine.project(history, aset, schedule, authorization=authorized)


def printed(name: str, line: str, year: int) -> float:
    """A printed 10-K value from the golden file, in $ millions."""
    with open(GOLDEN / name, newline="") as fh:
        for r in csv.DictReader(fh):
            if r["line_item"] == line and int(r["fiscal_year"]) == year:
                return int(r["value_thousands"]) / 1000
    raise KeyError((name, line, year))


GOLDEN_FILE = {  # accession -> the golden file transcribed from that 10-K (tests/golden/README.md)
    "0000047111-22-000017": "hsy_fy2021_10k.csv",
    "0000047111-23-000012": "hsy_fy2022_10k.csv",
    "0000047111-24-000009": "hsy_fy2023_10k.csv",
    "0000047111-25-000014": "hsy_fy2024_10k.csv",
    FY2025_10K: "hsy_fy2025_10k.csv",
}


def test_the_history_behind_the_mechanical_set_ties_to_the_printed_10ks(model):
    # FY2023-FY2025 are averaged, and FY2022 supplies their prior-year balances and growth base. Each
    # statement-year is compared with the golden file of the 10-K the history took it from.
    history, checked = model[0], 0
    for year in (2022, 2023, 2024, 2025):
        for statement in ("IS", "BS", "CF"):
            name = GOLDEN_FILE[history.accession[(statement, year)]]
            with open(GOLDEN / name, newline="") as fh:
                rows = [r for r in csv.DictReader(fh) if r["statement"] == statement and int(r["fiscal_year"]) == year]
            for r in rows:
                key = (r["line_item"], year)
                assert key in history.values, (statement, key, name)
                assert history.values[key] == pytest.approx(int(r["value_thousands"]) / 1000, abs=0.0005), (
                    statement, key, name)  # fmt: skip
                checked += 1
    assert checked == 208  # every printed line of those 12 statement-years (the golden scope is locked)


def test_history_as_of_a_date_uses_only_filings_accepted_by_its_close(hsy):
    before, after = load_history(hsy, HSY, BEFORE), load_history(hsy, HSY, AFTER)
    assert (before.base_year, after.base_year) == (2024, 2025)
    assert after.accession[("BS", 2025)] == FY2025_10K
    assert before.basis == "as_of:2026-02-17"


def windows_file(tmp_path: Path, *rows: str) -> Path:
    path = tmp_path / "windows.csv"
    path.write_text("cik,first_fiscal_year,last_fiscal_year,approved_in,source_ref\n" + "".join(r + "\n" for r in rows))
    return path


def test_the_model_reads_only_the_approved_window(hsy):
    # The cited record names the years G1 approved (D-031). The fixture also stores FY2017-FY2018, which
    # stay out: the approved window, not the earliest stored fact, decides what the model reads (J14, K3).
    window = read_windows(WINDOWS)[HSY]
    assert (window.first_year, window.last_year) == (2019, 2025) and window.approved_in.startswith("G1")
    history = load_history(hsy, HSY, AFTER, WINDOWS)
    assert history.years == tuple(range(2019, 2026))
    assert min(year for _, year in history.values) == 2019


def test_a_window_year_that_fails_accounting_qa_is_refused(hsy, tmp_path):
    # In the fixture, FY2018's tagged operating lines do not foot to its operating income.
    wider = windows_file(tmp_path, f'{HSY},2018,2025,"test approval",test')
    with pytest.raises(ValueError, match="FY2018 is_operating_income fail"):
        load_history(hsy, HSY, AFTER, wider)


def test_accounting_qa_runs_again_on_the_models_own_basis():
    """K3: an approved year is checked again on the model's basis. Inflating FY2025 total assets in the
    FY2025 10-K breaks the balance sheet for a model dated after that 10-K; one dated before it still loads."""
    con = connect()
    try:
        con.execute("UPDATE fact SET value = value + 1000000000 WHERE accession = ? AND concept = 'Assets' "
                    "AND period_end = DATE '2025-12-31'", [FY2025_10K])  # fmt: skip
        with pytest.raises(ValueError, match="FY2025 bs_assets_equal_claims fail"):
            load_history(con, HSY, AFTER, WINDOWS)
        assert load_history(con, HSY, BEFORE, WINDOWS).base_year == 2024
    finally:
        con.close()


def test_a_company_without_an_approved_window_is_refused(hsy, tmp_path):
    with pytest.raises(ValueError, match="no approved history window for CIK 47111"):
        load_history(hsy, HSY, AFTER, windows_file(tmp_path))


def test_a_year_after_the_window_is_refused_until_it_is_approved(hsy, tmp_path):
    # An approval through FY2024 covers a model dated before the FY2025 10-K, not one dated after it.
    through_2024 = windows_file(tmp_path, f'{HSY},2019,2024,"test approval",test')
    assert load_history(hsy, HSY, BEFORE, through_2024).base_year == 2024
    with pytest.raises(ValueError, match="FY2025 is available as of 2026-02-18 but outside the approved window "
                                         "FY2019-FY2024"):  # fmt: skip
        load_history(hsy, HSY, AFTER, through_2024)


@pytest.mark.parametrize(
    "rows",
    [
        (f'{HSY},2025,2019,"G1",x',),  # inverted
        (f"{HSY},2019,2025,,x",),  # no approval named
        (f'{HSY},2019,2025,"G1",x', f'{HSY},2020,2025,"G1",x'),  # two windows for one company
    ],
)
def test_an_inverted_unapproved_or_duplicate_window_is_refused(tmp_path, rows):
    with pytest.raises(ValueError, match="inverted, duplicate or unapproved window for CIK 47111"):
        read_windows(windows_file(tmp_path, *rows))


def test_point_in_time_a_later_filing_cannot_change_an_earlier_model():
    """assert_point_in_time: alter every value of the FY2025 10-K, its facts and the cited supplements to it,
    so the altered filing still foots (K3). Nothing stamped before its acceptance moves."""
    con = connect()
    try:
        before = load_history(con, HSY, BEFORE)
        cited, growth = amortization.load(con, before), organic.load(con, before, EVENTS, CONTRIBUTIONS)
        table = drivers.driver_table(before, cited, growth)
        set_id = drivers.mechanical_set(before, amortization=cited, organic=growth).set_id
        revenue_after = load_history(con, HSY, AFTER).require("revenue", 2025)
        con.execute("UPDATE fact SET value = value * 2 WHERE accession = ?", [FY2025_10K])
        con.execute("UPDATE override SET value = value * 2 WHERE accession = ?", [FY2025_10K])
        again = load_history(con, HSY, BEFORE)
        assert again.values == before.values
        cited_again = amortization.load(con, again)
        growth_again = organic.load(con, again, EVENTS, CONTRIBUTIONS)
        assert (cited_again, growth_again) == (cited, growth)
        assert drivers.driver_table(again, cited_again, growth_again).equals(table)
        assert drivers.mechanical_set(again, amortization=cited_again, organic=growth_again).set_id == set_id
        after = load_history(con, HSY, AFTER)
        assert after.require("revenue", 2025) == pytest.approx(2 * revenue_after)
        assert amortization.load(con, after).estimate[0] == pytest.approx(2 * 99.861)  # the altered filing
    finally:
        con.close()


def test_point_in_time_a_later_filing_cannot_change_a_projection():
    """assert_point_in_time for the whole model: a made-up filing accepted after D restates every FY2025
    10-K fact at double its value. The projection dated D, its benchmark and its sensitivity table do not
    move; a history dated after that filing reads it."""
    later = "0009999999-26-000001"
    con = connect()

    def run(as_of):
        history = load_history(con, HSY, as_of)
        growth = organic.load(con, history, EVENTS, CONTRIBUTIONS)
        aset = drivers.mechanical_set(history, amortization=amortization.load(con, history), organic=growth)
        schedule = schedules.from_instruments(debt.read_instruments(DEBT), history)
        m = engine.project(history, aset, schedule)
        return m, benchmark.compare(history, aset, schedule, m), sensitivity.table(history, aset, schedule)

    try:
        m, bench, table = run(AFTER)
        con.execute("INSERT INTO filing_acceptance SELECT ?, cik, form, DATE '2026-03-02', "
                    "TIMESTAMP '2026-03-02 15:00:00', snapshot_id FROM filing_acceptance WHERE accession = ?",
                    [later, FY2025_10K])  # fmt: skip
        con.execute("INSERT INTO filing SELECT ?, cik, form, DATE '2026-03-02', fy, fp FROM filing WHERE accession = ?",
                    [later, FY2025_10K])  # fmt: skip
        # Its supplemented lines too, so the later filing foots.
        con.execute("INSERT INTO override SELECT override_id || '-later', cik, kind, line_item, fiscal_year, ?, "
                    "value * 2, reason, citation, author, approved_by FROM override WHERE accession = ?",
                    [later, FY2025_10K])  # fmt: skip
        con.execute("INSERT INTO fact SELECT fact_id || '-later', cik, taxonomy, concept, unit, value * 2, "
                    "period_start, period_end, ?, form, DATE '2026-03-02', fy, fp, frame, snapshot_id FROM fact "
                    "WHERE accession = ?",
                    [later, FY2025_10K])  # fmt: skip
        m2, bench2, table2 = run(AFTER)
        assert m2.input_hash == m.input_hash
        for name in ("income_statement", "balance_sheet", "cash_flow", "debt", "valve", "checks"):
            assert getattr(m2, name).equals(getattr(m, name)), name
        assert bench2.equals(bench) and table2.equals(table)
        after = load_history(con, HSY, date(2026, 3, 3))
        assert after.accession[("IS", 2025)] == later
        assert after.require("revenue", 2025) == pytest.approx(2 * printed("hsy_fy2025_10k.csv", "revenue", 2025))
    finally:
        con.close()


def test_debt_schedule_is_the_cited_snapshot_of_the_opening_balance_sheet(model):
    _, _, s, _ = model
    assert (s.base_date, s.source) == (date(2025, 12, 31), FY2025_10K)
    assert len(s.tranches) == 13
    assert sum(t.principal for t in s.tranches) == pytest.approx(5143.639)  # Note 4 principal, thousands
    first = s.tranches[0]
    assert (first.instrument_id, first.principal, first.coupon, first.maturity) == (
        "hsy-note-2026-2300",
        500.0,
        pytest.approx(0.023),
        date(2026, 8, 15),
    )
    # Short-term debt by tier (J5, D-042): foreign bank borrowings 218.546; commercial paper nil (1,145.6 a
    # year earlier); no revolver draws.
    assert (s.bank_opening, s.cp_opening, s.revolver_opening) == (pytest.approx(218.546), 0.0, 0.0)
    assert s.capacity == pytest.approx(1875.0)  # the revolver to 2030-10-21
    assert s.expiry == date(2030, 10, 21)
    assert s.bank_limit == pytest.approx(517.062)  # the bank lines: never committed capacity (L54)
    assert s.other_debt == pytest.approx(73.510 - 32.628)  # finance leases + carrying adjustment


def test_later_debt_snapshots_are_diagnostics_dated_by_their_filings(model):
    # L4 (D-042): only snapshots whose filing the model's date allows, and never an input.
    history = model[0]
    frame = debt.read_instruments(DEBT)
    assert schedules.later_snapshots(frame, history, {FY2025_10K}).empty
    one = schedules.later_snapshots(frame, history, {FY2025_10K, Q1_10Q})
    assert one.as_of.tolist() == [date(2026, 3, 29)]
    assert (one.commercial_paper[0], one.bank_borrowings[0]) == (0.0, pytest.approx(169.455))
    every = schedules.later_snapshots(frame, history, {FY2025_10K, Q1_10Q, Q2_10Q, Q3_10Q}).set_index("as_of")
    assert every.loc[date(2026, 9, 27), "commercial_paper"] == pytest.approx(269.116)
    assert every.loc[date(2026, 9, 27), "notes_principal"] == pytest.approx(5143.639 - 500)  # the 2026 note repaid
    assert every.revolver_commitment.tolist() == pytest.approx([1875.0] * 3)


def test_a_model_dated_before_the_fy2025_10k_gets_no_later_debt_snapshot(hsy):
    before = load_history(hsy, HSY, BEFORE)
    with pytest.raises(ValueError, match="no cited debt snapshot at 2024-12-31"):
        schedules.from_instruments(debt.read_instruments(DEBT), before)


def test_mechanical_set_is_a_labelled_draft_equal_to_the_history(hsy, model, authorized):
    history, aset, _, _ = model
    assert (aset.scenario, aset.status, aset.label) == ("mechanical", "draft", drivers.MECHANICAL_LABEL_CITED)
    assert aset.pending_judgments() == list(PENDING)
    cited, growth = amortization.load(hsy, history), organic.load(hsy, history, EVENTS, CONTRIBUTIONS)
    assert asm.verify_history_bases(aset, drivers.driver_history(history, cited, growth, authorized)) == []
    # Independently of the XBRL feed: the gross margin basis equals the printed FY2023-FY2025 statements.
    margins = [printed("hsy_fy2025_10k.csv", "gross_profit", y) / printed("hsy_fy2025_10k.csv", "revenue", y)
               for y in (2023, 2024, 2025)]  # fmt: skip
    assert aset.value("gross_margin", 1) == pytest.approx(sum(margins) / 3, rel=1e-6)
    sales = {y: printed("hsy_fy2025_10k.csv", "revenue", y) for y in (2023, 2024, 2025)}
    sales[2022] = printed("hsy_fy2024_10k.csv", "revenue", 2022)  # the latest basis takes FY2022 from the FY2024 10-K
    reported = [sales[y] / sales[y - 1] - 1 for y in (2023, 2024, 2025)]
    # R22: FY2025 less the disclosed net M&A effect (approximately 1 point); FY2024's is not disclosed (L46),
    # so the average mixes bases and says so (J11).
    assert aset.value("revenue_growth", 1) == pytest.approx((sum(reported) - 0.01) / 3, rel=1e-6)
    assert aset.get("revenue_growth").basis == "hist_avg_3y:revenue_growth_mixed"
    rationale = aset.get("revenue_growth").rationale
    assert rationale.startswith("mixed-basis growth average of FY2023-FY2025 net sales (J11)")
    assert "FY2024 reported, adjusted growth unavailable" in rationale
    assert f"FY2025 excluding approximately 1 pp of disclosed net M&A ({FY2025_10K})" in rationale
    # Restructuring is its own line, paid in cash the same year; the rest of the operating gap stays
    # in other_operating (J7, K2).
    restructuring = [printed("hsy_fy2025_10k.csv", "restructuring_costs", y) for y in (2023, 2024, 2025)]
    assert aset.get("restructuring").basis == "hist_avg_3y"
    assert aset.value("restructuring", 1) == pytest.approx(sum(restructuring) / 3, abs=1e-9)  # -16.69 $m
    assert aset.value("other_operating", 1) == pytest.approx(0.0, abs=1e-9)  # HSY prints no other operating line


def test_amortization_is_cited_from_the_filings_behind_the_history(hsy, model):
    history, aset, _, m = model
    cited = amortization.load(hsy, history)
    # FY2025 10-K, intangible assets note: estimated amortization for 2026-2030, at 2025-12-31.
    assert cited.source == FY2025_10K
    assert cited.estimate == pytest.approx((99.861, 98.769, 98.769, 97.598, 93.843))
    assert aset.get("amortization").values == cited.estimate
    assert aset.get("amortization").basis == f"guidance:{FY2025_10K}"  # J10: the filing, not a generic label
    buckets = aset.get("amortization").source_ref
    assert "FY2026 FiniteLivedIntangibleAssetsAmortizationExpenseNextTwelveMonths" in buckets
    assert "FY2030 FiniteLivedIntangibleAssetsAmortizationExpenseYearFive" in buckets
    assert m.cash_flow.loc["amortization", 2026] == pytest.approx(99.861)
    # Expense by year, from the filing behind each year's cash-flow statement.
    expense = {y: cited.expense[y] for y in (2023, 2024, 2025)}
    assert expense == pytest.approx({2023: 88.771, 2024: 84.640, 2025: 85.398})
    assert cited.expense_source[2025] == history.accession[("CF", 2025)] == FY2025_10K
    # Depreciation rate = (printed D&A - amortization) / printed opening net PP&E, FY2023-FY2025 mean.
    d_and_a = {y: printed("hsy_fy2025_10k.csv", "d_and_a", y) for y in (2023, 2024, 2025)}
    ppe = {2022: printed("hsy_fy2023_10k.csv", "ppe_net", 2022), 2023: printed("hsy_fy2024_10k.csv", "ppe_net", 2023),
           2024: printed("hsy_fy2025_10k.csv", "ppe_net", 2024)}  # fmt: skip
    rates = [(d_and_a[y] - cited.expense[y]) / ppe[y - 1] for y in (2023, 2024, 2025)]
    assert aset.value("depreciation_rate", 1) == pytest.approx(sum(rates) / 3, rel=1e-9)


def test_growth_without_disclosed_acquisitions_follows_the_models_date(hsy, model):
    after = organic.load(hsy, model[0], EVENTS, CONTRIBUTIONS)
    assert {y: after.status[y] for y in (2023, 2024, 2025)} == {
        2023: "no_revenue_perimeter_change",
        2024: "not_disclosed",
        2025: "disclosed",
    }
    assert (after.adjustment[2025], after.approximate[2025], after.source[2025]) == (0.01, True, FY2025_10K)
    before = organic.load(hsy, load_history(hsy, HSY, BEFORE), EVENTS, CONTRIBUTIONS)
    assert before.adjustment[2022] == pytest.approx(0.043)  # FY2022: 4.3 points from acquisitions
    assert 2025 not in before.status  # the FY2025 10-K is not out at that date


def test_a_model_dated_before_the_fy2025_10k_uses_the_fy2024_estimate(hsy):
    cited = amortization.load(hsy, load_history(hsy, HSY, BEFORE))
    assert cited.source == FY2024_10K
    assert cited.estimate == pytest.approx((82.221, 82.174, 81.081, 81.081, 79.553))  # at 2024-12-31


def test_the_estimate_covers_five_years_so_a_longer_mechanical_horizon_is_refused(hsy, model):
    history = model[0]
    with pytest.raises(ValueError, match="covers 5 years, not 6"):
        drivers.mechanical_set(history, 6, amortization.load(hsy, history))


def test_mechanical_projection_passes_every_check(model, authorized):
    history, aset, _, m = model
    failures = m.checks[m.checks.status != "pass"]
    assert failures.empty, failures.to_string()
    assert m.years == (2026, 2027, 2028, 2029, 2030)
    assert m.status == "draft" and "not a base case" in m.label
    v = m.valve
    assert v.loc["capacity", 2029] == pytest.approx(1875.0)
    # No rollover of bank borrowings is assumed (placeholder 0): all 218.546 falls due at the FY2026 year end,
    # with a full year's interest at the bank tier's rate; the revolver funds it (L1, L2; D-042).
    assert (v.loc["bank_due", 2026], v.loc["bank_closing", 2026]) == (pytest.approx(218.546), 0.0)
    assert v.loc["draw", 2026] > 0 and (v.loc["bank_due", [2027, 2028, 2029, 2030]] == 0).all()
    assert v.loc["debt_due", 2026] == pytest.approx(218.546)  # the 2026 note is re-issued, so not due
    assert v.loc["principal_due_gross", 2026] == pytest.approx(500 + 218.546)
    assert m.income_statement.loc["interest_expense_short_term", 2026] == pytest.approx(
        -aset.value("bank_rate", 1) * 218.546)  # fmt: skip
    # As of 2026-02-18 only the 10-K's ~$470m remains (L5): program purchases of 213.3 a year use it up in
    # FY2028, so FY2029 needs no draw and nothing is due at the revolver's maturity.
    plan = m.buybacks
    assert plan.loc["budget_open", 2026] == pytest.approx(470.0)
    assert plan.loc["program"].tolist() == pytest.approx([213.3, 213.3, 43.4, 0.0, 0.0])
    assert plan.loc["program_cut"].tolist() == pytest.approx([0.0, 0.0, 169.9, 213.3, 213.3])
    assert plan.loc["remaining 2023-12"].tolist() == pytest.approx([256.7, 43.4, 0.0, 0.0, 0.0])
    # The drivers are the cited columns' means (N6, D-043): program 239.9, 400.0, 0 and offset 25.0, 94.2,
    # 0. Each year's two add up to the standardized repurchases within the columns' $0.1m printing; the
    # residual (about $0.001m a year) is left out of the forecast.
    assert authorized.program_history == {2023: 239.9, 2024: 400.0, 2025: 0.0}
    assert authorized.offset_history == {2023: 25.0, 2024: 94.2, 2025: 0.0}
    assert plan.loc["offset"].tolist() == pytest.approx([(25.0 + 94.2) / 3] * 5, rel=1e-12)
    for y in (2023, 2024, 2025):
        total = -history.require("buybacks", y)
        assert abs(authorized.program_history[y] + authorized.offset_history[y] - total) < 0.2
    assert (m.cash_flow.loc["buybacks"] == -(plan.loc["program"] + plan.loc["offset"])).all()
    assert v.loc["draw", 2029] == 0 and v.loc["due_at_expiry", 2030] == 0 and v.loc["capacity", 2030] == 0
    assert (v.loc["min_cash_shortfall"] == 0).all() and (v.loc["funding_gap"] == 0).all()
    assert m.income_statement.loc["revenue", 2026] == pytest.approx(
        history.require("revenue", 2025) * (1 + aset.value("revenue_growth", 1))
    )


def test_known_purchases_and_the_new_authorization_bind_the_run_dated_after_the_10qs(model_nov):
    """L5 (Codex, D-042) as of 2026-11-28: the 10-K's ~$470m, the $500m added in June 2026, and the first
    nine months' purchases (program 200.0, offset 239.4) as FY2026 floors. The FY2026 outflow is 452.7,
    above the 439.4 already disclosed; the cap binds in FY2030."""
    history, aset, _, m, auth = model_nov
    assert auth.base_remaining == {"2023-12": 470.0} and auth.added == ((1, "2026-06", 500.0, Q2_10Q),)
    assert auth.programs[1].approved == date(2026, 6, 30)  # month precision: the month's last day (N2)
    [known] = auth.known
    assert (known.year, known.program, known.offset, known.through) == (1, 200.0, 239.4, date(2026, 9, 27))
    assert auth.reconciliation.disclosed.tolist() == [470.073, 270.073, 270.0]
    assert auth.reconciliation.bridged.tolist() == pytest.approx([470.0, 270.0, 270.0])
    plan = m.buybacks
    assert plan.loc["program"].tolist() == pytest.approx([213.3, 213.3, 213.3, 213.3, 970 - 200 - 13.3 - 3 * 213.3])
    assert plan.loc["offset", 2026] == 239.4 and plan.loc["program_cut", 2030] == pytest.approx(213.3 - 116.8)
    assert -m.cash_flow.loc["buybacks", 2026] == pytest.approx(213.3 + 239.4)
    # N3: FY2026's 13.3 above the known 200.0 is the implied fourth quarter; no offset is added to the 239.4.
    assert (plan.loc["program_implied", 2026], plan.loc["offset_implied", 2026]) == (pytest.approx(13.3), 0.0)
    # N2: the 2023 program is used first, and the June 2026 program only once it is used up (FY2028).
    assert plan.loc["remaining 2023-12"].tolist() == pytest.approx([256.7, 43.4, 0.0, 0.0, 0.0])
    assert plan.loc["remaining 2026-06"].tolist() == pytest.approx([500.0, 500.0, 330.1, 116.8, 0.0])
    # The larger FY2026 outflow is drawn on the revolver; the FY2029 draws are repaid at its maturity,
    # 2030-10-21, with interest to that day (J9), and FY2030 cash ends below the minimum but above zero.
    v = m.valve
    assert v.loc["due_at_expiry", 2030] == v.loc["revolver_closing", 2029] > 0
    assert m.income_statement.loc["interest_expense_short_term", 2030] == pytest.approx(
        -aset.value("valve_rate", 5) * v.loc["revolver_closing", 2029] * 294 / 365)  # fmt: skip
    assert v.loc["min_cash_shortfall", 2030] > 0
    assert (v.loc["funding_gap"] == 0).all() and (v.loc["debt_service_shortfall"] == 0).all()
    assert (m.checks.status == "pass").all()
    table = benchmark.compare(history, aset, model_nov[2], m, authorization=auth).set_index("conclusion")
    assert (table.status == "pass").all(), table.to_string()
    assert abs(table.loc["min_liquidity", "difference"]) == pytest.approx(4.851, abs=0.001)


def test_the_interest_convention_changes_no_hsy_conclusion(model, authorized):
    history, aset, schedule, m = model
    table = benchmark.compare(history, aset, schedule, m, authorization=authorized).set_index("conclusion")
    assert list(table.index) == ["benchmark_valid", *benchmark.TIMINGS, *benchmark.AMOUNTS]
    assert (table.status == "pass").all(), table.to_string()
    assert table.loc["first_funding_gap_year", "model"] == "none"
    # K1: 0.05% of FY2025 net sales of $11,692.576m, fixed before the run.
    assert table.loc["min_liquidity", "tolerance"] == pytest.approx(5.846288)
    # As of 2026-02-18 the authorization cap leaves no draw at FY2029's end (L5), so only the FY2026 draw
    # and its FY2027-FY2028 repayment move: 0.046 (1.366 uncapped in increment 2d; 4.851 as of
    # 2026-11-28, test_known_purchases_and_the_new_authorization...). Well within K1's 5.85.
    assert abs(table.loc["min_liquidity", "difference"]) == pytest.approx(0.046, abs=0.001)  # $m
    assert table.loc["first_cash_floor_breach_year", "model"] == "none"


def test_every_sensitivity_row_balances_and_lower_growth_lowers_income(model, authorized):
    history, aset, schedule, m = model
    t = sensitivity.table(history, aset, schedule, authorization=authorized)
    assert (t.note == "").all(), t.to_string()
    assert t.cumulative_net_income[0] == pytest.approx(m.income_statement.loc["net_income"].sum(), rel=1e-15)
    growth = t[t.driver == "revenue_growth"].set_index("step").cumulative_net_income
    assert growth[-0.02] < growth[-0.01] < t.cumulative_net_income[0] < growth[0.01] < growth[0.02]


def test_opening_balance_sheet_is_the_printed_fy2025_balance_sheet(model):
    _, _, _, m = model
    for line in engine.ASSETS + engine.CLAIMS:
        try:
            expected = printed("hsy_fy2025_10k.csv", line, 2025)
        except KeyError:
            continue  # a line not printed on the FY2025 balance sheet
        assert m.balance_sheet.loc[line, 2025] == pytest.approx(expected, abs=0.0005), line


def test_the_2026_maturity_accrues_to_its_date_and_is_reissued(model):
    _, aset, _, m = model
    rows = m.debt[m.debt.fiscal_year == 2026].set_index("instrument_id")
    note = rows.loc["hsy-note-2026-2300"]
    assert note.repaid == 500.0
    assert note.interest == pytest.approx(500 * 0.023 * 227 / 365)  # 2025-12-31 to 2026-08-15
    refi = rows.loc["hsy-note-2026-2300/refi"]
    assert refi.issued == 500.0  # refinance_share is a pending judgment of 1.0
    assert refi.maturity == date(2036, 8, 15)
    assert refi.interest == pytest.approx(500 * aset.value("refinance_coupon", 1) * 138 / 365)
    debenture_2027 = m.debt[(m.debt.fiscal_year == 2027) & (m.debt.instrument_id == "hsy-deb-2027-7200")].iloc[0]
    assert debenture_2027.interest == pytest.approx(193.639 * 0.072 * 227 / 365)


def test_model_command_prints_a_labelled_draft_and_its_checks(tmp_path, capsys):
    path = tmp_path / "hsy.duckdb"
    con = db.connect(path)
    db.load_companyfacts(con, FIXTURE)
    db.load_submissions(con, SUBMISSIONS)
    db.load_overrides(con, OVERRIDES)
    con.close()
    base = ["model", "--db", str(path), "--cik", str(HSY), "--debt", str(DEBT), "--buybacks", str(BUYBACKS)]
    assert cli.main([*base, "--as-of", "2026-02-18"]) == 0
    out = capsys.readouterr().out
    assert "DRAFT: not approved under H5" in out and "not a base case" in out
    assert f"opening balance sheet FY2025 from {FY2025_10K}" in out
    assert "checks: 95/95 pass" in out
    assert f"pending judgments (placeholders): {', '.join(PENDING)}" in out
    assert "annual-only forecast: every year from FY2026 is projected from the FY2025 annual statements" in out
    assert "annual model: balances at year ends only, so it cannot establish funding sufficiency within a year" in out
    assert "revolver: 1,875.0 $m committed to 2030-10-21" in out
    assert "bank borrowings: no disclosed term; 0% of each year's opening balance assumed rolled over" in out
    assert "funding_gap is the pro forma funding need after distributions" in out
    assert "later debt disclosures available at D: none" in out  # the 10-Qs came later
    assert (
        "repurchase authorization bridge (K4, L5; uses disclosures after the opening balance sheet): remaining "
        f"at 2025-12-31 2023-12 470.0 $m ({FY2025_10K})" in out
    )
    assert "known purchases in the forecast years: none disclosed by D" in out
    assert "plan (mechanical: capped and floored visibly; remaining: each program's balance at the year end" in out
    assert "program purchases cut to the authorization: FY2028 169.9, FY2029 213.3, FY2030 213.3 $m" in out
    assert "revenue_growth: hist_avg_3y:revenue_growth_mixed; mixed-basis growth average" in out
    assert "amounts within 0.05% of FY2025 revenue, 5.85 $m): 6/6 pass" in out
    assert "amortization" in out and "the 10-K's amortization estimate" in out
    assert "sensitivity (D-037)" not in out  # only on request
    assert cli.main([*base, "--as-of", "2026-02-18", "--sensitivity"]) == 0
    out = capsys.readouterr().out
    assert "sensitivity (D-037)" in out and "gross_margin -0.020" in out
    # After the three 10-Qs: the June authorization in sequence, and FY2026's implied fourth quarter (N2, N3).
    assert cli.main([*base, "--as-of", "2026-11-28"]) == 0
    out = capsys.readouterr().out
    assert (f"added: program 2026-06, 500.0 $m, approved by 2026-06-30, counted from FY2026; used once the earlier "
            f"programs are used up, never for purchases before its approval (N2) ({Q2_10Q})") in out  # fmt: skip
    assert ("program 213.3 = 200.0 known + 13.3 implied after 2026-09-27; offset 239.4 = 239.4 known + 0.0 "
            "implied (N3)") in out  # fmt: skip
    assert "program purchases cut to the authorization: FY2030 96.5 $m" in out and "checks: 95/95 pass" in out
    assert cli.main([*base, "--as-of", "2026-02-17"]) == 1
    # Before the FY2025 10-K the base is FY2024, for which no repurchase authorization is cited: refused.
    assert "no cited remaining repurchase authorization at 2024-12-31" in capsys.readouterr().err


PICKED = (*PENDING, "buybacks_offset")  # Guohuan's twelve base-case picks in the guided H5 (D-059)
SCENARIO = ("gross_margin", "revenue_growth")  # where bear and bull differ from the base case


@pytest.mark.parametrize("scenario", ["base", "bear", "bull"])
def test_the_h5_sets_hold_guohuans_picks(model_nov, scenario):
    # D-059: Guohuan picked each driver below with buttons in a guided walk-through (basis judgment:Guohuan,
    # the reason as the rationale), kept the other drivers at the mechanical set's values and bases, and approved
    # the base case. Bear and bull are the base case with growth and gross margin at the lowest and highest of
    # FY2023-FY2025. The bear set fails the D-006 benchmark gate on amounts only; Guohuan kept K1 for it (D-061,
    # L68). The last line holds that failure to the two amount rows, so a moved timing conclusion fails here.
    history, aset, schedule, _, auth = model_nov
    s, base = asm.load_toml(DRAFTS / f"hsy_{scenario}.toml"), asm.load_toml(DRAFTS / "hsy_base.toml")
    assert s.scenario == scenario and s.pending_judgments() == []
    assert (s.status, s.approved_by) == (("approved", "Guohuan") if scenario == "base" else ("draft", None))
    moved = {a.key for a in s.assumptions if (a.values, a.basis) != (aset.get(a.key).values, aset.get(a.key).basis)}
    assert moved == {*PICKED, *(SCENARIO if scenario != "base" else ())}
    assert all(s.get(k).basis == "judgment:Guohuan" and "Guohuan's pick (guided H5, D-059)" in s.get(k).rationale
               for k in PICKED)  # fmt: skip
    assert all((s.get(k).values, s.get(k).basis) == (base.get(k).values, base.get(k).basis) for k in PICKED)
    assert s.get("buybacks_offset").values[0] == auth.known_in(1).offset == 239.4
    assert s.get("buyback_new_authorization").values == (0.0, 0.0, 0.0, 0.0, 500.0)
    assert (s.get("refinance_share").values[0], s.get("refinance_tenor_years").values[0]) == (1.0, 5.0)
    if scenario != "base":
        margin = drivers.driver_history(history)["gross_margin"]
        pick, growth = (min, 0.003338) if scenario == "bear" else (max, 0.071569)
        assert s.get("gross_margin").values == (pick(margin[y] for y in (2023, 2024, 2025)),) * 5
        assert s.get("gross_margin").basis == ("hist_last" if scenario == "bear" else "judgment:Guohuan")
        assert s.get("revenue_growth").values == pytest.approx((growth,) * 5, abs=5e-7)
    m = engine.project(history, s, schedule, authorization=auth)
    assert (m.checks.status == "pass").all() and m.buybacks.loc["offset", 2026] == 239.4
    table = benchmark.compare(history, s, schedule, m, authorization=auth).set_index("conclusion")
    failed = sorted(table.index[table.status == "fail"])
    assert failed == (["min_headroom", "min_liquidity"] if scenario == "bear" else [])  # amounts only (L68)


DOWNSIDE_GUOHUAN = ("revenue_growth", "gross_margin", "sga_pct_revenue", "dio_days", "refinance_coupon")
DOWNSIDE_CLAUDE = ("valve_rate", "cp_rate", "bank_rate", "dividend_growth")  # at Guohuan's instruction (D-081)


def test_the_downside_set_holds_the_walkthrough_picks(model_nov):
    # D-081 (slice 4a, CC10): one linked downside from FY2027 (FY2026 keeps the base, nine months reported). Guohuan
    # picked five drivers with buttons, then told Claude to choose the rest; Guohuan approved the set. It fails the
    # D-006 gate on amounts only, like bear (D-061): kept as review evidence, never presented as validated.
    history, _, schedule, _, auth = model_nov
    s, base = asm.load_toml(DRAFTS / "hsy_downside.toml"), asm.load_toml(DRAFTS / "hsy_base.toml")
    assert (s.scenario, s.status, s.approved_by, s.set_id[:12]) == ("downside", "approved", "Guohuan", "7c1f5d970097")
    moved = {a.key for a in s.assumptions if (a.values, a.basis) != (base.get(a.key).values, base.get(a.key).basis)}
    assert moved == {*DOWNSIDE_GUOHUAN, *DOWNSIDE_CLAUDE}
    assert all(s.get(k).basis == "judgment:Guohuan" for k in DOWNSIDE_GUOHUAN)
    assert all(s.get(k).basis == "judgment:Claude" for k in DOWNSIDE_CLAUDE)
    assert all(s.get(k).values[0] == base.get(k).values[0] for k in moved)  # FY2026 keeps the base
    assert s.get("revenue_growth").values[1:] == (-0.02, -0.02, 0.01, 0.01)
    assert s.get("gross_margin").values[1:] == (0.30, 0.30, 0.33, 0.36)
    assert s.get("sga_pct_revenue").values[1:] == (0.225,) * 4
    assert s.get("dio_days").values[1:] == pytest.approx((base.get("dio_days").values[0] + 10,) * 4)
    assert s.get("refinance_coupon").values[1:] == (0.06,) * 4
    assert all(s.get(k).values[1:] == (0.049,) * 4 for k in ("valve_rate", "cp_rate", "bank_rate"))
    assert s.get("dividend_growth").values[1:] == (0.05,) * 4
    m = engine.project(history, s, schedule, authorization=auth)
    assert (m.checks.status == "pass").all()
    table = benchmark.compare(history, s, schedule, m, authorization=auth).set_index("conclusion")
    assert sorted(table.index[table.status == "fail"]) == ["min_headroom", "min_liquidity"]  # amounts only
    assert table.loc["first_funding_gap_year", "model"] == 2028
    assert table.loc["min_liquidity", "difference"] == pytest.approx(-37.746, abs=1e-3)


STRESSES = {  # D-084 (slice 4c): name -> (set id, moved keys, step FY2027-FY2030, D-006 min_liquidity difference)
    "revenue": ("25f8cecd3a75", ("revenue_growth",), -0.02, -7.022),
    "margin": ("8cb7415402f9", ("gross_margin",), -0.04, -25.295),
    "rates": ("95b9b096ab90", ("refinance_coupon", "valve_rate", "cp_rate", "bank_rate"), 0.02, -6.265),
    "inventory": ("8ce9b9dff71e", ("dio_days",), 10.0, -8.380),
}


@pytest.mark.parametrize("name", STRESSES)
def test_each_one_factor_stress_moves_one_driver_from_fy2027(model_nov, name):
    # D-084 (slice 4c): one driver of the approved base moved by a fixed step from FY2027 to FY2030, everything else
    # held (D-037's mechanics); sizes Claude's under Guohuan's standing instruction. Each fails the D-006 gate on the
    # amounts only, like bear and the downside (D-061): kept as review evidence, never presented as validated.
    history, _, schedule, _, auth = model_nov
    set_id, keys, step, difference = STRESSES[name]
    s, base = asm.load_toml(DRAFTS / f"hsy_stress_{name}.toml"), asm.load_toml(DRAFTS / "hsy_base.toml")
    assert (s.scenario, s.status, s.set_id[:12]) == (f"stress_{name}", "approved", set_id)
    assert s.approved_by == "Claude, under Guohuan's standing instruction"
    moved = {a.key for a in s.assumptions if (a.values, a.basis) != (base.get(a.key).values, base.get(a.key).basis)}
    assert moved == set(keys) and all(s.get(k).basis == "judgment:Claude" for k in keys)
    for k in keys:
        first = base.get(k).values[0]
        assert s.get(k).values == pytest.approx((first, *(first + step,) * 4))  # FY2026 keeps the base
    m = engine.project(history, s, schedule, authorization=auth)
    assert (m.checks.status == "pass").all()
    table = benchmark.compare(history, s, schedule, m, authorization=auth).set_index("conclusion")
    assert sorted(table.index[table.status == "fail"]) == ["min_headroom", "min_liquidity"]  # amounts only
    assert table.loc["min_liquidity", "difference"] == pytest.approx(difference, abs=1e-3)


LEVELS = {"HQMCB10YR": 6.02, "DFF": 3.88}  # usable at the close of 2026-11-28 (`aegis macro`)
YEARS = (2026, 2027, 2028, 2029, 2030)


def test_the_macro_set_links_its_rates_to_published_ones_from_fy2027(model_nov):
    # D-086 (slice 4d-i): new borrowing priced off published rates plus stated spreads from FY2027, and a mild sales
    # slowdown by judgment; numbers Claude's under Guohuan's standing instruction. Fails the D-006 gate on amounts
    # only (D-061).
    history, _, schedule, _, auth = model_nov
    s, base = asm.load_toml(DRAFTS / "hsy_macro.toml"), asm.load_toml(DRAFTS / "hsy_base.toml")
    assert (s.scenario, s.status, s.set_id[:12]) == ("macro", "approved", "57855bfc31e8")
    moved = {a.key for a in s.assumptions if (a.values, a.basis) != (base.get(a.key).values, base.get(a.key).basis)}
    assert moved == {"refinance_coupon", "valve_rate", "cp_rate", "bank_rate", "revenue_growth"}
    assert s.get("refinance_coupon").basis == "macro_link:HQMCB10YR+100bp@FY2027"
    assert all(s.get(k).basis == "macro_link:DFF+200bp@FY2027" for k in ("valve_rate", "cp_rate", "bank_rate"))
    assert s.get("refinance_coupon").values[1:] == pytest.approx((0.0702,) * 4)
    assert s.get("valve_rate").values[1:] == pytest.approx((0.0588,) * 4)
    assert s.get("revenue_growth").values[1:3] == (0.01, 0.02) and all(s.get(k).values[0] == base.get(k).values[0]
                                                                       for k in moved)  # fmt: skip
    assert asm.verify_macro_links(s, LEVELS, YEARS) == []
    m = engine.project(history, s, schedule, authorization=auth)
    assert (m.checks.status == "pass").all()
    table = benchmark.compare(history, s, schedule, m, authorization=auth).set_index("conclusion")
    assert sorted(table.index[table.status == "fail"]) == ["min_headroom", "min_liquidity"]
    assert table.loc["min_liquidity", "difference"] == pytest.approx(-11.151, abs=1e-3)


def test_a_macro_link_must_match_its_series():
    s = asm.load_toml(DRAFTS / "hsy_macro.toml")

    def relinked(key, **change):
        return dataclasses.replace(s, assumptions=tuple(dataclasses.replace(a, **change) if a.key == key else a
                                                        for a in s.assumptions))  # fmt: skip

    assert asm.verify_macro_links(s, {**LEVELS, "DFF": 3.89}, YEARS) == [
        f"{k}: macro_link:DFF+200bp@FY2027 is {3.89 / 100 + 200 / 10_000!r} from FY2027, set says {s.get(k).values}"
        for k in ("bank_rate", "cp_rate", "valve_rate")]  # fmt: skip
    assert "no percent value of HQMCB10YR" in asm.verify_macro_links(s, {"DFF": 3.88}, YEARS)[0]
    (bad,) = asm.verify_macro_links(relinked("refinance_coupon", basis="macro_link:HQMCB10YR+1pt"), LEVELS, YEARS)
    assert "is not macro_link:<series>" in bad
    (early,) = asm.verify_macro_links(relinked("refinance_coupon", basis="macro_link:HQMCB10YR+100bp"), LEVELS, YEARS)
    assert "from FY2026" in early  # without @FY2027 the base FY2026 value must match too
    (outside,) = asm.verify_macro_links(relinked("refinance_coupon", basis="macro_link:HQMCB10YR+100bp@FY2031"),
                                        LEVELS, YEARS)  # fmt: skip
    assert "outside the forecast" in outside
    minus = relinked("refinance_coupon", basis="macro_link:HQMCB10YR-100bp@FY2027",
                     values=(s.get("refinance_coupon").values[0], *(0.0502,) * 4))  # fmt: skip
    assert asm.verify_macro_links(minus, LEVELS, YEARS) == []


def test_the_model_command_refuses_a_set_whose_links_do_not_match(tmp_path, capsys, monkeypatch):
    path = tmp_path / "hsy.duckdb"
    con = db.connect(path)
    db.load_companyfacts(con, FIXTURE)
    db.load_submissions(con, SUBMISSIONS)
    db.load_overrides(con, OVERRIDES)
    con.close()
    args = ["model", "--db", str(path), "--cik", str(HSY), "--debt", str(DEBT), "--buybacks", str(BUYBACKS),
            "--as-of", "2026-11-28", "--assumptions", str(DRAFTS / "hsy_macro.toml")]  # fmt: skip
    seen = []

    def levels(dff):
        def read(con, as_of, *rest):
            seen.append(as_of)
            return pd.DataFrame({"series_id": ["HQMCB10YR", "DFF", "FXUSDCAD"], "units": ["Percent", "Percent",
                                 "Canadian dollars per US dollar"], "value": [6.02, dff, 1.4219]})  # fmt: skip

        return read

    monkeypatch.setattr(cli.macro, "latest_values", levels(3.88))
    cli.main(args)  # it runs (exit 2 here is the D-006 gate failing on amounts, as for the stress sets)
    out = capsys.readouterr()
    assert "checks: 95/95 pass" in out.out and "macro-linked" not in out.err
    assert seen == [date(2026, 11, 28)]  # point in time: the series usable at the cutoff
    monkeypatch.setattr(cli.macro, "latest_values", levels(4.10))
    assert cli.main(args) == cli.EXIT_QA_FAILED
    out = capsys.readouterr()
    assert "macro-linked bases that do not match the series:" in out.err and "checks:" not in out.out  # refused
