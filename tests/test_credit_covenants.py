"""Section 5.03 covenant reconstruction (M3 increment 1, slices 1b-i and 1b-ii; Codex EE and FF, D-065, D-066)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from aegis.credit import covenants as cov
from aegis.credit import quarterly as q

ROOT = Path(__file__).resolve().parents[1]
HSY = ROOT / "tests/fixtures/hsy_covenant_facts.json"
FY = (date(2025, 1, 1), date(2025, 12, 31))
M = Decimal(1_000_000)


def year(net_income, tax, gross, cap, income, cik=999):
    """Four quarters that are one fiscal year, amounts in $ millions (exact)."""
    values = {"net_income": net_income, "income_tax": tax, "gross_interest_expense": gross,
              "capitalized_interest": cap, "interest_income": income}  # fmt: skip
    values = {k: Decimal(str(v)) * M for k, v in values.items()}
    col = q.Column("fy", "k-2025", FY[0], FY[1], values, {})
    return q.FourQuarters(cik, FY[1], date(2026, 3, 1), (col,), {k: float(v / M) for k, v in values.items()}, ())


def test_the_definition_cites_section_5_03_and_each_defined_term():
    terms = {t.term: t for t in cov.DEFINITION}
    assert terms["Financial covenant"].clause == "Section 5.03"
    assert "not less than 2.0 to 1.0" in terms["Financial covenant"].contract
    assert terms["Consolidated Interest Expense"].contract == "net interest expense plus capitalized interest"
    assert "interest expense minus capitalized interest and interest income" in [t.contract for t in cov.DEFINITION]
    assert "non-recurring non-cash charges" in terms["Pre-Tax Income from Continuing Operations"].contract
    assert Decimal("2.0") == cov.THRESHOLD and "0001628280-25-045714" in cov.SOURCE


def test_the_bridge_is_net_income_plus_net_interest_plus_tax_over_net_interest_plus_capitalized():
    # Hand-derived: net interest 110 - 10 - 10 = 90; PTI 80 + 90 + 30 = 200; CIE 90 + 10 = 100.
    r = cov.calculate(year(80, 30, 110, 10, 10), (), {"k-2025"})
    assert r.lines["consolidated_net_interest_expense"] == 90 * M
    assert (r.pti_usd, r.cie_usd, r.ratio) == (200 * M, 100 * M, Decimal(2))


def test_a_ratio_of_exactly_2_0_passes_and_a_dollar_less_fails():
    at = cov.calculate(year(80, 30, 110, 10, 10), (), {"k-2025"})
    assert at.outcome == "pass" and at.headroom_usd == 0 and at.decline_to_threshold == 0
    below = cov.calculate(year("79.999999", 30, 110, 10, 10), (), {"k-2025"})
    assert below.pti_usd == 200 * M - 1 and below.outcome == "fail"
    assert below.headroom_usd == -1 and below.decline_to_threshold is None


@pytest.mark.parametrize("income", [10, 12])  # CIE of zero, then negative (interest income above gross interest)
def test_a_denominator_of_zero_or_less_is_indeterminate(income):
    r = cov.calculate(year(80, 30, 10, 0, income), (), {"k-2025"})
    assert r.cie_usd <= 0
    assert (r.ratio, r.outcome, r.headroom_usd, r.decline_to_threshold) == (None, "indeterminate", None, None)


def test_a_loss_fails_and_shows_no_decline_to_threshold():
    r = cov.calculate(year(-150, 10, 110, 10, 10), (), {"k-2025"})
    assert r.pti_usd < 0 and r.outcome == "fail" and r.decline_to_threshold is None


def test_headroom_and_the_decline_to_threshold():
    r = cov.calculate(year(280, 30, 110, 10, 10), (), {"k-2025"})  # PTI 400, CIE 100
    assert r.headroom_usd == 200 * M and r.decline_to_threshold == Decimal("0.5")


HEADER = ",".join(cov.FIELDS)


def adj(aid, direction="add", amount="1000000", clause=cov.CLAUSES[1], nature="non-cash", approved=True,
        accession="k-2025", start="2025-04-01", end="2025-06-29", locator="Note 9, depreciation"):  # fmt: skip
    who, where = ("Guohuan (test)", "test") if approved else ("", "")
    return (f'{aid},999,{start},{end},{accession},"{locator}",Caption,{amount},{direction},{clause},{nature},'
            f'"contract text (test)",reason,{who},{where}')  # fmt: skip


def write(path, rows):
    path.write_text("\n".join([HEADER, *rows]) + "\n")
    return path


def test_only_approved_adjustments_count_and_pending_ones_show_their_effect(tmp_path):
    rows = [
        adj("a1"),  # approved add-back, counted
        adj("a2", "remove", "500000", cov.CLAUSES[0], approved=False, locator="Note 3, gain"),  # pending
        adj("a3", accession="later-10q", locator="Note 9, other"),  # filing not available at the cutoff
        adj("a4", start="2024-04-01", end="2024-06-30", locator="Note 9, prior year"),
    ]  # outside the quarters
    adjustments = cov.read_adjustments(write(tmp_path / "a.csv", rows))
    r = cov.calculate(year(80, 30, 110, 10, 10), adjustments, {"k-2025"})
    assert [a.adjustment_id for a in r.counted] == ["a1"] and [a.adjustment_id for a in r.pending] == ["a2"]
    assert r.pti_usd == 200 * M + 1_000_000 and r.lines["approved_adjustments"] == 1_000_000
    assert r.pending_effect_usd == -500_000  # removing a non-recurring gain would lower PTI: not a bound (EE3)
    assert r.compliance is None and r.label == cov.ADJUSTED  # approved rows counted, no review yet


@pytest.mark.parametrize(("rows", "message"), [
    ([adj("a1"), adj("a1", locator="Note 9, other")], "listed twice"),
    ([adj("a1"), adj("a2")], "counted twice"),
    ([adj("a1", nature="cash")], "non-cash charges only"),
    ([adj("a1", direction="remove")], "non-cash charges only"),
    ([adj("a1", amount="-5")], "amount must be positive"),
    ([adj("a1").replace("Guohuan (test),test", "Guohuan (test),")], "both who approved it and where"),
])  # fmt: skip
def test_the_adjustment_table_refuses_bad_rows(tmp_path, rows, message):
    with pytest.raises(ValueError, match=message):
        cov.read_adjustments(write(tmp_path / "a.csv", rows))


def test_a_cash_amount_needs_the_gains_and_losses_clause_and_a_contractual_basis(tmp_path):
    (a,) = cov.read_adjustments(write(tmp_path / "a.csv", [adj("a1", clause=cov.CLAUSES[0], nature="cash")]))
    assert a.contract_basis and a.effect_usd == 1_000_000
    bad = write(tmp_path / "b.csv", [adj("a1").replace('"contract text (test)"', '""')])
    with pytest.raises(ValueError, match="contractual basis"):
        cov.read_adjustments(bad)


def test_the_committed_adjustment_and_review_tables():
    (g,) = cov.read_adjustments(ROOT / cov.ADJUSTMENTS)
    assert (g.adjustment_id, g.accession, g.amount_usd) == ("hsy-2025-goodwill-impairment", "0001628280-26-008586",
                                                            6_403_000)  # fmt: skip
    # The 10-K's MD&A dates the charge to Q4 2025; Guohuan approved it (D-067).
    assert (g.period_start, g.period_end) == (date(2025, 9, 29), FY[1]) and g.approved and g.nature == "non-cash"
    (rv,) = cov.read_reviews(ROOT / cov.REVIEWS)
    assert (rv.cik, rv.test_date, rv.cutoff) == (47111, date(2026, 9, 27), date(2026, 11, 28))
    assert "Guohuan" in rv.reviewed_by


def reviewed(tmp_path, r, sha=None):
    p = tmp_path / "reviews.csv"
    p.write_text(
        ",".join(cov.REVIEW_FIELDS)
        + "\n"
        + f"{r.cik},{r.test_date},{r.cutoff},{sha or r.bridge_sha256},Guohuan (test),test,hand check (test)\n"
    )
    return cov.read_reviews(p)  # fmt: skip


def test_a_matching_review_gives_the_conclusion_and_any_change_makes_it_stale(tmp_path):
    adjustments = cov.read_adjustments(write(tmp_path / "a.csv", [adj("a1")]))
    first = cov.calculate(year(80, 30, 110, 10, 10), adjustments, {"k-2025"})
    assert first.compliance is None and first.label == cov.ADJUSTED
    reviews = reviewed(tmp_path, first)
    r = cov.calculate(year(80, 30, 110, 10, 10), adjustments, {"k-2025"}, reviews=reviews)
    assert (r.compliance, r.label, r.bridge_sha256) == ("pass", cov.REVIEWED, first.bridge_sha256)
    changed = cov.calculate(year(81, 30, 110, 10, 10), adjustments, {"k-2025"}, reviews=reviews)  # a moved input
    assert changed.compliance is None and changed.bridge_sha256 != first.bridge_sha256
    assert cov.calculate(year(80, 30, 110, 10, 10), (), {"k-2025"}, reviews=reviews).compliance is None  # row gone
    wrong = reviewed(tmp_path, first, "0" * 64)
    assert cov.calculate(year(80, 30, 110, 10, 10), adjustments, {"k-2025"}, reviews=wrong).compliance is None


def test_a_review_cannot_conclude_while_a_row_is_pending_or_unresolved(tmp_path):
    for rows in ([adj("a1", approved=False)], [adj("a1", start="2024-10-01", end="2025-03-30")]):
        adjustments = cov.read_adjustments(write(tmp_path / "a.csv", rows))
        first = cov.calculate(year(80, 30, 110, 10, 10), adjustments, {"k-2025"})
        r = cov.calculate(year(80, 30, 110, 10, 10), adjustments, {"k-2025"}, reviews=reviewed(tmp_path, first))
        assert r.compliance is None and (r.pending or r.unresolved)


def test_a_row_that_straddles_the_four_quarters_is_unresolved_not_counted(tmp_path):
    adjustments = cov.read_adjustments(write(tmp_path / "a.csv", [adj("a1", start="2024-10-01", end="2025-03-30")]))
    r = cov.calculate(year(80, 30, 110, 10, 10), adjustments, {"k-2025"})
    assert [a.adjustment_id for a in r.unresolved] == ["a1"] and not r.counted and r.pti_usd == 200 * M


@pytest.mark.parametrize(("line", "message"), [
    ("999,2025-12-31,2026-03-01,abc,Guohuan (test),test,", "needs the bridge hash"),
    ("999,2025-12-31,2026-03-01,abc,Guohuan (test),test,x\n999,2025-12-31,2026-03-01,def,G,t,x", "listed twice"),
])  # fmt: skip
def test_the_review_table_refuses_bad_rows(tmp_path, line, message):
    p = tmp_path / "r.csv"
    p.write_text(",".join(cov.REVIEW_FIELDS) + "\n" + line + "\n")
    with pytest.raises(ValueError, match=message):
        cov.read_reviews(p)


@pytest.fixture
def hsy(con):
    data = json.loads(HSY.read_text())
    con.executemany("INSERT INTO filing VALUES (?, ?, ?, ?, ?, ?)", data["filings"])
    con.executemany("INSERT INTO filing_acceptance VALUES (?, ?, ?, ?, ?, ?)", data["acceptance"])
    con.executemany("INSERT INTO fact VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", data["facts"])
    return con


PATHS = {"inputs_path": ROOT / q.INPUTS, "adjustments_path": ROOT / cov.ADJUSTMENTS}
APPROVAL = {
    "windows_path": ROOT / q.QUARTER_WINDOWS,
    "annual_path": ROOT / "data/curated/history_windows.csv",
    "reviews_path": ROOT / cov.REVIEWS,
}


def test_the_covenant_test_refuses_unapproved_quarters(hsy, tmp_path):
    empty = tmp_path / "q.csv"
    empty.write_text("cik,period_end,approved_in,qa_evidence,source_ref\n")
    with pytest.raises(ValueError, match="2025-09-28, 2026-09-27"):
        cov.covenant_test(
            hsy, 47111, date(2026, 9, 27), date(2026, 11, 28), **PATHS, **{**APPROVAL, "windows_path": empty}
        )


def test_hersheys_reviewed_covenant_at_2026_09_27_passes(hsy):
    r = cov.covenant_test(hsy, 47111, date(2026, 9, 27), date(2026, 11, 28), **PATHS, **APPROVAL)
    (rv,) = cov.read_reviews(ROOT / cov.REVIEWS)
    assert (r.compliance, r.label, r.bridge_sha256) == ("pass", cov.REVIEWED, rv.bridge_sha256)
    # Guohuan's hand check, $ thousands: 1,793,601 + 524,909 + 196,531 + 6,403 = 2,521,444; CIE 196,531 + 9,301.
    assert (r.pti_usd, r.cie_usd) == (2_521_444_000, 205_832_000)
    assert r.headroom_usd == 2_109_780_000 and round(r.ratio, 2) == Decimal("12.25")
    later = cov.covenant_test(hsy, 47111, date(2026, 9, 27), date(2026, 11, 30), **PATHS, **APPROVAL)
    assert later.compliance is None  # another cutoff is not what was reviewed


@pytest.mark.parametrize(("test_date", "ratio"), [(date(2026, 3, 29), "8.21"), (date(2026, 6, 28), "10.23")])
def test_hersheys_first_and_second_quarters_run_but_are_not_reviewed(hsy, test_date, ratio):
    r = cov.covenant_test(hsy, 47111, test_date, date(2026, 11, 28), **PATHS, **APPROVAL)
    assert round(r.ratio, 2) == Decimal(ratio) and r.label == cov.ADJUSTED and r.compliance is None
    assert [a.adjustment_id for a in r.counted] == ["hsy-2025-goodwill-impairment"]


def test_hersheys_analysis_to_2026_09_27_never_concludes(hsy):
    r = cov.analysis(hsy, 47111, date(2026, 9, 27), date(2026, 11, 28), **PATHS)
    # Printed, $ thousands: pretax 1,214,208 + 1,948,978 - 844,676; interest expense, net 190,206 + 148,456 -
    # 142,131; capitalized 11,978 + 7,055 - 9,732 (FY2025 10-K; Q3 2026 10-Q, both columns).
    # plus the approved Q4 2025 goodwill add-back, 6,403.
    assert r.pti_usd == (2_318_510 + 196_531 + 6_403) * 1000
    assert r.cie_usd == (196_531 + 9_301) * 1000
    assert r.headroom_usd == r.pti_usd - 2 * r.cie_usd == 2_109_780_000
    assert r.outcome == "pass" and round(r.ratio, 2) == Decimal("12.25")
    assert r.compliance is None and cov.ADJUSTED in r.label and cov.ANALYSIS_ONLY in r.label  # never a conclusion
    assert [a.adjustment_id for a in r.counted] == ["hsy-2025-goodwill-impairment"] and not r.unresolved


def test_hersheys_fiscal_2025_reads_the_approved_annual_window(hsy):
    r = cov.covenant_test(hsy, 47111, date(2025, 12, 31), date(2026, 11, 28), **PATHS, **APPROVAL)
    # FY2025 10-K, $ thousands: pretax 1,214,208, interest expense, net 190,206, capitalized 11,978.
    assert (r.pti_usd, r.cie_usd) == ((1_214_208 + 190_206 + 6_403) * 1000, (190_206 + 11_978) * 1000)
    assert round(r.ratio, 2) == Decimal("6.98") and r.label == cov.ADJUSTED and r.compliance is None  # not reviewed
    assert [a.adjustment_id for a in r.counted] == ["hsy-2025-goodwill-impairment"] and not r.pending


def test_the_covenant_reads_nothing_filed_after_the_cutoff(hsy):
    with pytest.raises(ValueError, match="no 10-Q available at 2026-10-28"):
        cov.analysis(hsy, 47111, date(2026, 9, 27), date(2026, 10, 28), **PATHS)
