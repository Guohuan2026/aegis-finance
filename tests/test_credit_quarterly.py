"""Four-quarter covenant inputs (M3 increment 1, slice 1a; Codex DD, D-064)."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import pytest

from aegis.credit import quarterly as q
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
HSY = ROOT / "tests/fixtures/hsy_covenant_facts.json"
CIK = 999
CONCEPTS = {  # input -> concept, as in the cited map
    "pretax_income": "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
    "income_tax": "IncomeTaxExpenseBenefit",
    "net_income": "NetIncomeLoss",
    "gross_interest_expense": "InterestExpenseDebt",
    "capitalized_interest": "InterestCostsCapitalizedAdjustment",
    "interest_income": "InvestmentIncomeInterest",
    "net_interest_expense": "InterestIncomeExpenseNonoperatingNet",
}


def column(pretax, tax, gross, cap, income):
    """One duration column in USD thousands, consistent by construction (the tie-outs hold)."""
    net_interest = gross - cap - income
    return {"pretax_income": pretax, "income_tax": tax, "net_income": pretax - tax, "gross_interest_expense": gross,
            "capitalized_interest": cap, "interest_income": income, "net_interest_expense": -net_interest}  # fmt: skip


def add_filing(con, accession, form, filed, accepted, columns):
    """`columns`: {(start, end): {input: amount in USD thousands}}; amounts as the concept is tagged."""
    con.execute("INSERT INTO filing VALUES (?, ?, ?, ?, NULL, NULL)", [accession, CIK, form, filed])
    if accepted is not None:
        con.execute(
            "INSERT INTO filing_acceptance VALUES (?, ?, ?, ?, ?, 'test')", [accession, CIK, form, filed, accepted]
        )
    for (start, end), values in columns.items():
        for name, amount in values.items():
            fid = db.key_hash(accession, name, start, end)
            con.execute(
                "INSERT INTO fact VALUES (?, ?, 'us-gaap', ?, 'USD', ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, 'test')",
                [fid, CIK, CONCEPTS[name], amount * 1000, start, end, accession, form, filed],
            )


FY24 = (date(2024, 1, 1), date(2024, 12, 31))
FY25 = (date(2025, 1, 1), date(2025, 12, 31))
YTD25 = (date(2025, 1, 1), date(2025, 9, 28))
YTD26 = (date(2026, 1, 1), date(2026, 9, 27))


def company(con, *, comparative=None, q3_2025_accepted=datetime(2025, 10, 30, 12), cmp_start=YTD25[0]):
    """A 10-K for FY2025, the Q3 2025 10-Q and the Q3 2026 10-Q (with its comparative column)."""
    add_filing(con, "k-2025", "10-K", date(2026, 2, 17), datetime(2026, 2, 17, 12),
               {FY25: column(1200, 300, 240, 12, 30), FY24: column(1000, 250, 200, 10, 20)})  # fmt: skip
    add_filing(con, "q3-2025", "10-Q", date(2025, 10, 30), q3_2025_accepted, {YTD25: column(850, 280, 180, 10, 25)})
    cmp = comparative or column(850, 280, 180, 10, 25)
    add_filing(con, "q3-2026", "10-Q", date(2026, 10, 29), datetime(2026, 10, 29, 12),
               {YTD26: column(1950, 475, 170, 7, 15), (cmp_start, YTD25[1]): cmp})  # fmt: skip


def test_the_input_map_is_cited_and_names_every_input():
    inputs = q.load_inputs(ROOT / q.INPUTS)
    assert set(CONCEPTS) | {"nci_income", "restructuring_charges"} == set(inputs)
    assert all(d.caption and d.source for defs in inputs.values() for d in defs)
    assert {n for n, defs in inputs.items() if not defs[0].required} == {"nci_income", "restructuring_charges"}
    assert inputs["net_interest_expense"][0].sign == -1  # tagged negative (net expense), used as a positive amount


def test_four_quarters_are_the_prior_year_plus_this_year_to_date_less_last_year_to_date(con):
    company(con)
    r = q.four_quarters(con, CIK, date(2026, 9, 27), date(2026, 11, 28), ROOT / q.INPUTS)
    # Hand-derived, $m: 1,200 + 1,950 - 850; net interest (240-12-30) + (170-7-15) - (180-10-25).
    assert r.values["pretax_income"] == pytest.approx(2.300)
    assert r.values["net_interest_expense"] == pytest.approx(0.198 + 0.148 - 0.145)
    assert r.values["capitalized_interest"] == pytest.approx(0.012 + 0.007 - 0.010)
    assert [(c.label, c.accession) for c in r.columns] == [("fy", "k-2025"), ("ytd", "q3-2026"),
                                                           ("ytd_comparative", "q3-2026")]  # fmt: skip
    assert r.failed == () and r.require_clean() is r
    assert {c.name: c.status for c in r.checks if c.kind != "filing_tie_out"} == {
        "comparative_starts_with_prior_year": "pass", "same_length_a_year_apart": "pass",
        "comparative_as_first_reported": "pass"}  # fmt: skip
    assert r.period_ends == (YTD25[1], FY25[1], YTD26[1]) and r.fiscal_year_ends == (FY25[1],)


def test_a_fiscal_year_end_reads_the_10k_alone(con):
    company(con)
    r = q.four_quarters(con, CIK, FY25[1], date(2026, 11, 28), ROOT / q.INPUTS)
    assert [c.label for c in r.columns] == ["fy"] and r.values["pretax_income"] == pytest.approx(1.2)


def test_a_filing_counts_only_from_the_close_after_its_acceptance(con):
    company(con)
    with pytest.raises(ValueError, match="no 10-Q available at 2026-10-28"):
        q.four_quarters(con, CIK, date(2026, 9, 27), date(2026, 10, 28), ROOT / q.INPUTS)
    assert q.four_quarters(
        con, CIK, date(2026, 9, 27), date(2026, 10, 29), ROOT / q.INPUTS
    ).values  # 12:00 UTC is before that day's close


def test_a_restated_comparative_fails_the_basis_check(con):
    company(con, comparative=column(860, 282, 180, 10, 25))
    r = q.four_quarters(con, CIK, date(2026, 9, 27), date(2026, 11, 28), ROOT / q.INPUTS)
    (basis,) = [c for c in r.checks if c.kind == "basis"]
    assert basis.status == "fail" and "restated" in basis.detail
    with pytest.raises(ValueError, match="comparative_as_first_reported"):
        r.require_clean()


def test_without_the_prior_year_10q_the_basis_is_unchecked_not_passed(con):
    company(con, q3_2025_accepted=datetime(2026, 11, 30, 12))  # not yet available at the cutoff
    r = q.four_quarters(con, CIK, date(2026, 9, 27), date(2026, 11, 28), ROOT / q.INPUTS)
    (basis,) = [c for c in r.checks if c.kind == "basis"]
    assert basis.status == "unchecked" and r.failed == ()


def test_a_comparative_that_starts_elsewhere_than_the_prior_year_fails_alignment(con):
    company(con, cmp_start=date(2025, 1, 5))
    r = q.four_quarters(con, CIK, date(2026, 9, 27), date(2026, 11, 28), ROOT / q.INPUTS)
    assert [c.name for c in r.failed] == ["comparative_starts_with_prior_year"]


def test_interest_components_that_do_not_tie_to_the_net_line_fail(con):
    bad = column(850, 280, 180, 10, 25) | {"interest_income": 30}  # 5,000 $ off, beyond display rounding
    company(con, comparative=bad)
    r = q.four_quarters(con, CIK, date(2026, 9, 27), date(2026, 11, 28), ROOT / q.INPUTS)
    assert ("interest_tie_out", "ytd_comparative") in {(c.name, c.column) for c in r.failed}


def test_a_missing_required_input_is_refused(con):
    company(con)
    con.execute("DELETE FROM fact WHERE accession = 'q3-2026' AND concept = 'InvestmentIncomeInterest'")
    with pytest.raises(ValueError, match="interest_income is not reported in q3-2026"):
        q.four_quarters(con, CIK, date(2026, 9, 27), date(2026, 11, 28), ROOT / q.INPUTS)


def write(path: Path, rows: list[str]) -> Path:
    path.write_text("\n".join(["cik,period_end,approved_in,qa_evidence,source_ref", *rows]) + "\n")
    return path


def test_unapproved_quarters_are_refused_and_approved_ones_pass(tmp_path):
    windows = tmp_path / "w.csv"
    windows.write_text("cik,first_fiscal_year,last_fiscal_year,approved_in,source_ref\n999,2019,2025,G1 (test),test\n")
    ends = (YTD25[1], FY25[1], YTD26[1])
    empty = write(tmp_path / "q.csv", [])
    with pytest.raises(ValueError, match="2025-09-28, 2026-09-27"):  # the year end is approved by the annual window
        q.require_approved(CIK, ends, (FY25[1],), empty, windows)
    approved = write(tmp_path / "q2.csv", ["999,2025-09-28,Guohuan (test),qa run (test),test",
                                           "999,2026-09-27,Guohuan (test),qa run (test),test"])  # fmt: skip
    q.require_approved(CIK, ends, (FY25[1],), approved, windows)
    with pytest.raises(ValueError, match="needs an approval, QA evidence and a source"):
        q.read_quarter_windows(write(tmp_path / "q3.csv", ["999,2026-09-27,,,test"]))


def test_the_committed_quarterly_window_approves_hersheys_six_quarter_ends():
    (w,) = q.read_quarter_windows(ROOT / q.QUARTER_WINDOWS).values()  # Guohuan, 2026-12-03 (D-067)
    assert w.cik == 47111
    assert sorted(map(str, w.period_ends)) == ["2025-03-30", "2025-06-29", "2025-09-28", "2026-03-29", "2026-06-28",
                                               "2026-09-27"]  # fmt: skip
    assert all("Guohuan" in who and "9 of 9 checks pass" in qa for who, qa in w.approvals.values())


@pytest.fixture
def hsy(con):
    data = json.loads(HSY.read_text())
    con.executemany("INSERT INTO filing VALUES (?, ?, ?, ?, ?, ?)", data["filings"])
    con.executemany("INSERT INTO filing_acceptance VALUES (?, ?, ?, ?, ?, ?)", data["acceptance"])
    con.executemany("INSERT INTO fact VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", data["facts"])
    return con


def test_hersheys_four_quarters_to_2026_09_27_match_the_printed_statements(hsy):
    r = q.four_quarters(hsy, 47111, date(2026, 9, 27), date(2026, 11, 28), ROOT / q.INPUTS).require_clean()
    # Printed, $ thousands: FY2025 10-K; nine months 2026 and 2025 from the Q3 2026 10-Q (income statement, Note 4).
    assert r.values["pretax_income"] == pytest.approx((1_214_208 + 1_948_978 - 844_676) / 1000)
    assert r.values["net_interest_expense"] == pytest.approx((190_206 + 148_456 - 142_131) / 1000)
    assert r.values["capitalized_interest"] == pytest.approx((11_978 + 7_055 - 9_732) / 1000)
    assert r.values["gross_interest_expense"] == pytest.approx((236_784 + 170_749 - 176_817) / 1000)
    assert r.values["interest_income"] == pytest.approx((34_600 + 15_238 - 24_954) / 1000)
    assert [c.accession for c in r.columns] == ["0001628280-26-008586", "0001628280-26-068136", "0001628280-26-068136"]
    (basis,) = [c for c in r.checks if c.kind == "basis"]
    assert basis.status == "pass" and "0001628280-25-047471" in basis.detail  # the Q3 2025 10-Q's own column
    approved = (ROOT / q.QUARTER_WINDOWS, ROOT / "data/curated/history_windows.csv")
    q.require_approved(47111, r.period_ends, r.fiscal_year_ends, *approved)  # approved by Guohuan (D-067)


@pytest.mark.parametrize(("test_date", "ytd"), [(date(2026, 3, 29), "0001628280-26-028682"),
                                                (date(2026, 6, 28), "0001628280-26-050900"),
                                                (date(2025, 12, 31), None)])  # fmt: skip
def test_hersheys_other_test_dates_are_clean(hsy, test_date, ytd):
    r = q.four_quarters(hsy, 47111, test_date, date(2026, 11, 28), ROOT / q.INPUTS).require_clean()
    assert r.columns[0].accession == "0001628280-26-008586"
    assert (r.columns[1].accession if ytd else None) == ytd
