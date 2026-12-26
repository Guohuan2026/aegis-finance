"""Debt instruments and facilities: citations, validation and tie-outs to the filing (G1)."""

import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from aegis import debt
from aegis.standardize import statements as st
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json"
INSTRUMENTS = ROOT / "data/curated/debt_instruments.csv"
HSY, FY2025_10K, AS_OF = 47111, "0001628280-26-008586", date(2025, 12, 31)
CHECKS = ["ladder_year_1", "ladder_year_2", "ladder_year_3", "ladder_year_4", "ladder_year_5", "ladder_after_year_5",
          "ladder_total", "finance_leases", "long_term_carrying", "short_term_debt", "total_debt"]  # fmt: skip
QUARTER_CHECKS = ["finance_leases", "long_term_total", "long_term_carrying", "short_term_debt", "total_debt"]
QUARTERS = [  # (10-Q accession, quarter end, total debt on its balance sheet: short-term + current + long-term)
    ("0001628280-26-028682", date(2026, 3, 29), Decimal(5_357_899_000)),
    ("0001628280-26-050900", date(2026, 6, 28), Decimal(5_610_680_000)),
    ("0001628280-26-068136", date(2026, 9, 27), Decimal(4_690_477_000 + 436_012_000)),
]


@pytest.fixture(scope="module")
def hsy():
    con = db.connect()
    db.load_companyfacts(con, FIXTURE)
    return con, st.standardize(con, HSY, st.Basis.parse("as_first_reported"))


def test_curated_table_is_cited_and_complete():
    frame = debt.read_instruments(INSTRUMENTS)
    assert frame.citation.str.len().min() > 60
    assert frame.as_of.value_counts().sort_index().tolist() == [19, 18, 18, 18]  # 10-K, then three 10-Qs
    assert frame.approved_by.notna().all()  # approved by a person (H9, 2026-11-28); a new row needs a review
    frame = frame[frame.as_of == AS_OF]
    funded = frame[frame.kind.isin(debt.FUNDED)]
    assert len(funded) == 13
    assert funded.amount.sum() == Decimal(5_143_639_000)  # the debt note's principal total and ladder total
    revolver = frame.set_index("instrument_id").loc["hsy-revolver-2030"]
    assert (revolver.limit_amount, revolver.maturity_date) == (Decimal(1_875_000_000), date(2030, 10, 21))


def test_hsy_instruments_tie_to_the_fy2025_10k(hsy):
    con, std = hsy
    result = debt.tieouts(con, debt.read_instruments(INSTRUMENTS), std, FY2025_10K, AS_OF)
    assert list(result.check_name) == CHECKS
    assert (result.status == "pass").all(), result.to_string()
    assert (result.residual == 0).all()
    expected = result.set_index("check_name").expected
    assert expected["ladder_year_3"] == Decimal(850_000_000)  # XBRL: principal due in 2028
    assert expected["total_debt"] == Decimal(5_403_067_000)  # standardized from the balance sheet


def test_a_missing_instrument_breaks_its_bucket_and_the_totals(hsy):
    con, std = hsy
    frame = debt.read_instruments(INSTRUMENTS)
    result = debt.tieouts(con, frame[frame.instrument_id != "hsy-note-2033-4500"], std, FY2025_10K, AS_OF)
    failed = result[result.status == "fail"].set_index("check_name")
    assert set(failed.index) == {"ladder_after_year_5", "ladder_total", "long_term_carrying", "total_debt"}
    assert set(failed.residual) == {Decimal(-400_000_000)}


def test_nothing_passes_for_a_date_without_curated_instruments(hsy):
    """The FY2025 10-K also reports 2024 balances (finance leases fail: 0 curated vs 73,802 reported);
    it has no 2024 maturity ladder (missing input)."""
    con, std = hsy
    result = debt.tieouts(con, debt.read_instruments(INSTRUMENTS), std, FY2025_10K, date(2024, 12, 31))
    by_check = result.set_index("check_name").status
    assert "pass" not in set(by_check)
    assert by_check["finance_leases"] == "fail"
    assert set(by_check[by_check.index.str.startswith("ladder")]) == {"missing_input"}


@pytest.mark.parametrize(
    ("change", "message"),
    [({"citation": ""}, "citation and author"), ({"kind": "loan"}, "unknown kind"),
     ({"maturity_date": ""}, "needs coupon_pct"), ({"amount": ""}, "needs coupon_pct")],
)  # fmt: skip
def test_rows_without_citation_or_terms_are_refused(tmp_path, change, message):
    with open(INSTRUMENTS, newline="") as fh:
        rows = list(csv.DictReader(fh))
    rows[0] |= change
    path = tmp_path / "debt.csv"
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=debt.COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError, match=message):
        debt.read_instruments(path)


def test_instruments_load_into_the_store(con):
    assert debt.load_instruments(con, INSTRUMENTS) == 73
    assert debt.load_instruments(con, INSTRUMENTS) == 73  # replaced, not duplicated
    row = con.execute(
        """SELECT count(*), sum(amount) FILTER (WHERE kind IN ('note', 'debenture')) FROM debt_instrument
           WHERE as_of = ?""",
        [AS_OF],
    ).fetchone()
    assert row == (19, Decimal(5_143_639_000))


@pytest.mark.parametrize(("accession", "as_of", "total_debt"), QUARTERS)
def test_quarter_snapshots_tie_to_their_10q(hsy, accession, as_of, total_debt):
    con, _ = hsy
    result = debt.quarter_tieouts(con, debt.read_instruments(INSTRUMENTS), accession, as_of)
    assert list(result.check_name) == QUARTER_CHECKS
    assert (result.status == "pass").all(), result.to_string()
    assert (result.residual == 0).all()
    assert result.set_index("check_name").expected["total_debt"] == total_debt


def test_a_quarter_without_curated_rows_does_not_pass(hsy):
    con, _ = hsy
    frame = debt.read_instruments(INSTRUMENTS)
    accession, as_of, _ = QUARTERS[1]
    result = debt.quarter_tieouts(con, frame[frame.as_of != as_of], accession, as_of)
    assert set(result.status) == {"fail"}


def test_rollforward_finds_only_the_august_2026_maturity():
    result = debt.rollforward(debt.read_instruments(INSTRUMENTS))
    assert len(result) == 39  # 13 notes and debentures x 3 intervals
    moved = result[result.status != "unchanged"]
    assert moved[["instrument_id", "to_date", "opening", "closing", "status"]].values.tolist() == [
        ["hsy-note-2026-2300", date(2026, 9, 27), Decimal(500_000_000), Decimal(0), "matured"]
    ]


def test_rollforward_flags_a_change_without_a_maturity():
    frame = debt.read_instruments(INSTRUMENTS)
    q2 = (frame.as_of == date(2026, 6, 28)) & (frame.instrument_id == "hsy-note-2028-4550")
    frame.loc[q2, "amount"] = Decimal(450_000_000)
    frame = frame[~((frame.as_of == date(2026, 9, 27)) & (frame.instrument_id == "hsy-note-2030-1700"))]
    status = debt.rollforward(frame).set_index(["instrument_id", "to_date"]).status
    assert status[("hsy-note-2028-4550", date(2026, 6, 28))] == "unexplained"
    assert status[("hsy-note-2028-4550", date(2026, 9, 27))] == "unexplained"
    assert status[("hsy-note-2030-1700", date(2026, 9, 27))] == "missing"
