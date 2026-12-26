"""Aegis-adjusted operating EBITDA from Hershey's segment reconciliation, and the bridges.

Slice 2c; Codex II, D-070.
"""

from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

import pytest

from aegis import cli
from aegis.credit import adjusted as ad
from aegis.credit import covenants as cov
from aegis.credit import metrics as cm
from aegis.model import history as hist
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
REC = ROOT / ad.RECONCILIATION
APPROVALS = ROOT / ad.APPROVALS
WINDOWS = ROOT / hist.WINDOWS
NOV = date(2026, 11, 28)

# A synthetic FY2025, $ thousands as printed: segment income 400,123 - corporate 100,456 - MTM 30,789 - realignment
# 20,111 = operating profit 248,767, which the statements show as 248.767 $m; D&A 40.
BASE = [(2025, "total_segment_income", 400_123), (2025, "unallocated_corporate_expense", 100_456),
        (2025, "mtm_commodity_derivatives", 30_789), (2025, "business_realignment", 20_111),
        (2025, "operating_profit", 248_767)]  # fmt: skip


def history(operating_income: float = 248.767, accession: str = "A1") -> hist.History:
    values = {("operating_income", 2025): operating_income, ("d_and_a", 2025): 40.0}
    return hist.History(1, NOV, f"as_of:{NOV}", (2025,), values, {2025: date(2025, 12, 31)},
                        {("IS", 2025): accession, ("BS", 2025): accession, ("CF", 2025): accession})  # fmt: skip


def write_rec(path: Path, rows, accession: str = "A1") -> Path:
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(ad.REC_FIELDS)
        for year, line, amount in rows:
            w.writerow([1, year, line, amount, accession, 10, f"{line} caption"])
    return path


def write_approvals(path: Path, rec: Path, decisions: dict[str, str], stale: tuple[str, ...] = ()) -> Path:
    rows = ad.read_reconciliation(rec)
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(ad.APPROVAL_FIELDS)
        for item, decision in decisions.items():
            sha, n = ad.rows_hash(rows, 1, item)
            w.writerow([1, item, decision, "0" * 64 if item in stale else sha, n, "evidence", "Guohuan", "test"])
    return path


ALL = dict.fromkeys(ad.ITEMS, "add_back")


def year(tmp_path, rows=BASE, decisions=ALL, stale=(), h=None, accession="A1") -> ad.AdjustedYear:
    rec = write_rec(tmp_path / "rec.csv", rows, accession)
    appr = write_approvals(tmp_path / "appr.csv", rec, decisions, stale)
    (y,) = ad.adjusted_years(h or history(), rec, appr)
    return y


def test_adjusted_ebitda_by_hand(tmp_path):
    y = year(tmp_path)
    assert y.gaap_ebitda == pytest.approx(288.767) and y.reasons == ()
    assert y.adj_ebitda == pytest.approx(288.767 + 30.789 + 20.111)
    assert [t.status for t in y.ties] == ["pass", "pass"]
    assert [(i.item, i.decision, i.page) for i in y.items] == [("mtm_commodity_derivatives", "add_back", 10),
                                                               ("asset_impairment", "add_back", None),
                                                               ("business_realignment", "add_back", 10)]  # fmt: skip


def test_a_gain_lowers_adjusted_ebitda(tmp_path):
    rows = [*BASE[:2], (2025, "mtm_commodity_derivatives", -30_789), BASE[3], (2025, "operating_profit", 310_345)]
    y = year(tmp_path, rows, h=history(310.345))
    assert y.adj_ebitda == pytest.approx(310.345 + 40 - 30.789 + 20.111)


def test_an_excluded_item_is_left_out_and_shown_as_an_exclusion(tmp_path):
    y = year(tmp_path, decisions={**ALL, "business_realignment": "exclude"})
    assert y.adj_ebitda == pytest.approx(288.767 + 30.789)
    assert {i.item: i.decision for i in y.items}["business_realignment"] == "exclude"


@pytest.mark.parametrize(("decisions", "stale", "reason"), [
    ({k: v for k, v in ALL.items() if k != "mtm_commodity_derivatives"}, (), "mtm_commodity_derivatives: pending"),
    (ALL, ("business_realignment",), "business_realignment: its 1 rows changed since Guohuan decided"),
])  # fmt: skip
def test_a_pending_or_stale_decision_withholds_the_year(tmp_path, decisions, stale, reason):
    y = year(tmp_path, decisions=decisions, stale=stale)
    assert y.adj_ebitda is None and any(r.startswith(reason) for r in y.reasons)
    item, status = reason.split(": ")[0], "stale" if stale else "pending"
    assert {i.item: i.decision for i in y.items}[item] == status  # shown as undecided, never as an add-back


def test_an_added_row_makes_the_approval_stale(tmp_path):
    rec = write_rec(tmp_path / "rec.csv", BASE)
    appr = write_approvals(tmp_path / "appr.csv", rec, ALL)
    with open(rec, "a") as fh:
        fh.write("1,2024,business_realignment,5000,A0,9,later row\n")
    (y,) = ad.adjusted_years(history(), rec, appr)
    assert y.adj_ebitda is None and "business_realignment: its 2 rows changed" in y.reasons[0]


@pytest.mark.parametrize(("rows", "h", "tie"), [
    ([*BASE[:4], (2025, "operating_profit", 248_800)], None, "note"),
    (BASE, history(248.9), "statements"),
])  # fmt: skip
def test_a_failing_tie_out_withholds_the_year(tmp_path, rows, h, tie):
    y = year(tmp_path, rows, h=h)
    assert {t.name: t.status for t in y.ties}[tie] == "fail"
    assert y.adj_ebitda is None and y.reasons[0].startswith("tie-out fails")


def test_an_omitted_line_breaks_the_tie(tmp_path):
    y = year(tmp_path, [r for r in BASE if r[1] != "business_realignment"])
    assert y.adj_ebitda is None and y.ties[0].status == "fail"


def test_rows_from_another_filing_do_not_count(tmp_path):
    y = year(tmp_path, accession="A0")  # the income statement comes from A1 at this cutoff (II5)
    assert y.adj_ebitda is None and y.ties == ()
    assert (
        y.reasons[0] == f"no reconciliation rows from A1, the income statement's filing at {NOV} (rows exist from A0)"
    )


def test_a_missing_required_line_withholds_the_year(tmp_path):
    y = year(tmp_path, [r for r in BASE if r[1] != "unallocated_corporate_expense"])
    assert y.adj_ebitda is None and "lacks unallocated_corporate_expense" in y.reasons[0]


@pytest.mark.parametrize(("extra", "message"), [
    ("1,2025,stock_comp,1,A1,10,c", "unknown line"),
    ("1,2025,operating_profit,248767,A1,10,c", "listed twice"),
    ("1,2024,operating_profit,1,,10,c", "needs an accession and a caption"),
])  # fmt: skip
def test_the_reconciliation_refuses_bad_rows(tmp_path, extra, message):
    rec = write_rec(tmp_path / "rec.csv", BASE)
    with open(rec, "a") as fh:
        fh.write(extra + "\n")
    with pytest.raises(ValueError, match=message):
        ad.read_reconciliation(rec)


@pytest.mark.parametrize(("row", "message"), [
    ("1,goodwill,add_back,{sha},1,e,G,t", "items are"),
    ("1,asset_impairment,maybe,{sha},1,e,G,t", "decisions"),
    ("1,asset_impairment,add_back,{sha},1,e,,t", "needs a row hash, evidence, approved_by and approved_in"),
    ("1,asset_impairment,add_back,abc,1,e,G,t", "needs a row hash"),
])  # fmt: skip
def test_the_approvals_refuse_bad_rows(tmp_path, row, message):
    p = tmp_path / "a.csv"
    p.write_text(",".join(ad.APPROVAL_FIELDS) + "\n" + row.format(sha="a" * 64) + "\n")
    with pytest.raises(ValueError, match=message):
        ad.read_approvals(p)


def test_two_decisions_on_one_item_are_refused(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text(",".join(ad.APPROVAL_FIELDS) + "\n" + f"1,asset_impairment,add_back,{'a' * 64},1,e,G,t\n" * 2)
    with pytest.raises(ValueError, match="two decisions"):
        ad.read_approvals(p)


def test_the_committed_rows_are_hersheys_audited_reconciliations_and_the_approvals_bind_them():
    rows = ad.read_reconciliation(REC)
    sources = {r.fiscal_year: r.accession for r in rows}
    assert sources == {2019: "0000047111-22-000017", 2020: "0000047111-23-000012", 2021: "0000047111-24-000009",
                       2022: "0000047111-25-000014", 2023: "0001628280-26-008586", 2024: "0001628280-26-008586",
                       2025: "0001628280-26-008586"}  # fmt: skip
    approvals = ad.read_approvals(APPROVALS)  # Guohuan, 2026-12-04 (D-070)
    assert {a.item: a.decision for a in approvals} == ALL
    assert all("Guohuan" in a.approved_by for a in approvals)
    assert {i: d for i, (d, _) in ad.decisions(rows, approvals, 47111).items()} == ALL  # hashes match the rows


def load_hsy(con):
    """Hershey's trimmed companyfacts and submissions, plus the covenant facts (the FY2025 10-K and the 10-Qs)."""
    db.load_companyfacts(con, ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json")
    db.load_submissions(con, ROOT / "tests/fixtures/hsy_submissions_trimmed.json")
    db.load_overrides(con, ROOT / "data/curated/overrides.csv")
    for name in ("hsy_covenant_facts.json", "hsy_lease_facts.json"):
        data = json.loads((ROOT / "tests/fixtures" / name).read_text())
        con.executemany("INSERT OR IGNORE INTO filing VALUES (?, ?, ?, ?, ?, ?)", data["filings"])
        con.executemany("INSERT OR IGNORE INTO filing_acceptance VALUES (?, ?, ?, ?, ?, ?)", data["acceptance"])
        con.executemany("INSERT OR IGNORE INTO fact VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        data["facts"])  # fmt: skip
    return con


@pytest.fixture(scope="module")
def hsy():
    con = load_hsy(db.connect())
    yield con
    con.close()


def test_hersheys_adjusted_ebitda_equals_the_printed_10ks(hsy):
    h = hist.load_history(hsy, 47111, NOV, WINDOWS)
    years = {y.fiscal_year: y for y in ad.adjusted_years(h, REC, APPROVALS)}
    assert all(y.reasons == () for y in years.values()) and sorted(years) == list(range(2019, 2026))
    # Printed, $ thousands: operating profit + D&A, then the audited segment note's items.
    assert years[2025].adj_ebitda == pytest.approx((1_441_528 + 503_701 + 423_161 + 59_401) / 1000)
    assert years[2024].adj_ebitda == pytest.approx((2_898_232 + 455_255 - 460_437 + 117_536) / 1000)
    assert years[2019].adj_ebitda == pytest.approx((1_595_952 + 291_544 - 28_651 + 112_485 + 9_238) / 1000)
    rows = cm.history(hsy, 47111, NOV, cm.read_policy(ROOT / cm.POLICY), WINDOWS).metrics
    r = {(m.metric_id, m.fiscal_year): m.value for m in rows}
    assert r[("debt_to_adj_ebitda", 2025)] == pytest.approx((218_546 + 503_327 + 4_681_194) / 2_427_791)
    assert round(r[("adj_ebitda_to_net_interest", 2025)], 2) == 12.76


def test_hersheys_adjusted_ebitda_is_point_in_time(hsy):
    h = hist.load_history(hsy, 47111, date(2026, 2, 17), WINDOWS)  # before the FY2025 10-K
    years = {y.fiscal_year: y for y in ad.adjusted_years(h, REC, APPROVALS)}
    assert 2025 not in years and years[2022].adj_ebitda is not None  # FY2022's rows are from the FY2024 10-K
    for y in (2023, 2024):  # their income statement now comes from the FY2024 10-K; the rows are from FY2025's
        assert years[y].adj_ebitda is None and "0000047111-25-000014" in years[y].reasons[0]


def test_the_covenant_bridge_reaches_the_calculators_pti(hsy):
    h = hist.load_history(hsy, 47111, NOV, WINDOWS)
    b = ad.covenant_bridge(hsy, h, 2025, NOV, annual_path=WINDOWS,
                           windows_path=ROOT / "data/curated/quarterly_windows.csv",
                           inputs_path=ROOT / "data/curated/covenant_inputs.csv",
                           adjustments_path=ROOT / cov.ADJUSTMENTS, reviews_path=ROOT / cov.REVIEWS)  # fmt: skip
    lines = dict(b.lines)
    assert lines["GAAP-derived operating EBITDA"] == pytest.approx(1_945.229)
    assert lines["plus approved adjustment hsy-2025-goodwill-impairment"] == pytest.approx(6.403)
    assert b.pti == pytest.approx(1_410.817) and abs(b.residual) < 1e-9
    assert (b.label, b.compliance) == (cov.ADJUSTED, None)  # adjusted, not reviewed
    assert ad.covenant_bridge(hsy, h, 2024, NOV) is None  # FY2024 ends before the agreement


def test_the_bridge_cli(hsy, tmp_path, capsys):
    store = tmp_path / "store.duckdb"
    load_hsy(db.connect(store)).close()
    base = ["credit", "bridge", "--db", str(store), "--cik", "47111", "--as-of", "2026-11-28", "--windows",
            str(WINDOWS), "--reconciliation", str(REC), "--approvals", str(APPROVALS)]  # fmt: skip
    assert cli.main([*base, "--fiscal-year", "2025"]) == 0
    out = capsys.readouterr().out
    assert "2,427.791" in out and "= Section 5.03 PTI (bridge)" in out and "residual 0.000" in out
    assert "not a measure Hershey publishes" in out and "review pending" in out and "(p. 92)" in out
    assert cli.main([*base, "--fiscal-year", "2024"]) == 0
    assert "No Section 5.03 bridge: FY2024 ends before" in capsys.readouterr().out
    assert cli.main([*base, "--fiscal-year", "2018"]) == cli.EXIT_NOT_FOUND
