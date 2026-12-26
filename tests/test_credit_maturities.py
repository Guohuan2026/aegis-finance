"""The debt maturity ladder and dated liquidity (slice 2d-ii; Codex JJ6, JJ7, JJ9, D-072)."""

from __future__ import annotations

import csv
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from aegis import cli
from aegis.credit import maturities as mt
from aegis.credit import quarterly
from aegis.model import history as hist
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
INSTRUMENTS = ROOT / mt.INSTRUMENTS
WINDOWS = ROOT / hist.WINDOWS
NOV = date(2026, 11, 28)
YEAR_END = date(2025, 12, 31)
M = Decimal(1_000_000)


def load_hsy(con):
    """Hershey's trimmed companyfacts and submissions, the 10-K and 10-Q filings with their acceptance times, and
    the balance-sheet cash at each debt snapshot date."""
    db.load_companyfacts(con, ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json")
    db.load_submissions(con, ROOT / "tests/fixtures/hsy_submissions_trimmed.json")
    db.load_overrides(con, ROOT / "data/curated/overrides.csv")
    data = json.loads((ROOT / "tests/fixtures/hsy_covenant_facts.json").read_text())
    con.executemany("INSERT OR IGNORE INTO filing VALUES (?, ?, ?, ?, ?, ?)", data["filings"])
    con.executemany("INSERT OR IGNORE INTO filing_acceptance VALUES (?, ?, ?, ?, ?, ?)", data["acceptance"])
    con.executemany("INSERT OR IGNORE INTO fact VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", data["facts"])
    cash = json.loads((ROOT / "tests/fixtures/hsy_ladder_facts.json").read_text())["facts"]
    con.executemany("INSERT OR IGNORE INTO fact VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", cash)
    return con


@pytest.fixture(scope="module")
def hsy():
    con = load_hsy(db.connect())
    yield con
    con.close()


def edited(tmp_path: Path, change) -> Path:
    """A copy of the curated table with `change(row)` applied to every row (return None to drop the row)."""
    with open(INSTRUMENTS, newline="") as fh:
        reader = csv.DictReader(fh)
        fields, rows = reader.fieldnames, list(reader)
    path = tmp_path / "instruments.csv"
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(r for r in (change(dict(r)) for r in rows) if r is not None)
    return path


def test_hersheys_ladder_at_the_latest_quarter_equals_the_printed_10q(hsy):
    lad = mt.ladder(hsy, 47111, NOV, YEAR_END, str(INSTRUMENTS))
    assert (lad.as_of, lad.accession, lad.form) == (date(2026, 9, 27), "0001628280-26-068136", "10-Q")
    # Printed, $ thousands (Q3 2026 10-Q, Note 4): the long-term debt table by maturity.
    assert [(b.label, b.principal / 1000) for b in lad.buckets] == [
        ("rest of FY2026", 0), ("FY2027", 193_639), ("FY2028", 850_000), ("FY2029", 300_000), ("FY2030", 850_000),
        ("FY2031 and later", 2_450_000)]  # fmt: skip
    assert lad.funded == Decimal(4_643_639_000) and lad.buckets[2].instruments == (
        "hsy-note-2028-4550", "hsy-note-2028-4250")  # fmt: skip
    assert dict(lad.short_term) == {"Short-term foreign bank borrowings against lines of credit": 166_896_000,
                                    "U.S. commercial paper": 269_116_000}  # fmt: skip
    assert [c.status for c in lad.ties] == ["pass"] * 5 and lad.passed
    d, accession, checks = lad.year_end
    assert (d, accession) == (YEAR_END, "0001628280-26-008586") and len(checks) == 7
    assert all(c.status == "pass" for c in checks)  # the 2025-12-31 notes = the FY2025 10-K's tagged schedule


def test_hersheys_liquidity_infers_no_draws_while_the_debt_ties_out(hsy):
    lad = mt.ladder(hsy, 47111, NOV, YEAR_END, str(INSTRUMENTS))
    assert lad.cash == Decimal(676_688_000) and (lad.commitment, lad.expiry) == (1_875 * M, date(2030, 10, 21))
    assert lad.cp == Decimal(269_116_000) and (lad.draws, lad.draws_label) == (0, mt.DRAWS_INFERRED)  # JJ9
    assert lad.headroom == 1_875 * M - Decimal(269_116_000)


def test_a_failing_tie_out_leaves_draws_and_headroom_unavailable(hsy, tmp_path):
    drop_bank = lambda r: None if (r["instrument_id"], r["as_of"]) == ("hsy-st-foreign-bank", "2026-09-27") else r  # noqa: E731
    lad = mt.ladder(hsy, 47111, NOV, YEAR_END, str(edited(tmp_path, drop_bank)))
    assert {c.name: c.status for c in lad.ties}["short_term_debt"] == "fail" and not lad.passed
    assert lad.draws is None and lad.headroom is None and "do not all pass" in lad.draws_label


def test_stated_draws_are_used_as_stated(hsy, tmp_path):
    def draw(r):
        if (r["instrument_id"], r["as_of"]) == ("hsy-revolver-2030", "2026-09-27"):
            r["amount"] = "100000000"
        return r

    lad = mt.ladder(hsy, 47111, NOV, YEAR_END, str(edited(tmp_path, draw)))
    assert (lad.draws, lad.draws_label) == (100 * M, "as stated in the filing")
    assert lad.headroom == 1_775 * M - Decimal(269_116_000)


def test_the_ladder_is_point_in_time(hsy):
    # Before the Q3 10-Q (filed 2026-10-29): the June snapshot, with the August 2026 note still to mature.
    lad = mt.ladder(hsy, 47111, date(2026, 10, 28), YEAR_END, str(INSTRUMENTS))
    assert lad.as_of == date(2026, 6, 28) and lad.buckets[0].principal == 500 * M
    assert lad.buckets[0].instruments == ("hsy-note-2026-2300",) and lad.funded == Decimal(5_143_639_000)
    # Before the FY2025 10-K (filed 2026-02-17 after the close): no snapshot at all.
    with pytest.raises(ValueError, match="available at 2026-02-17"):
        mt.ladder(hsy, 47111, date(2026, 2, 17), YEAR_END, str(INSTRUMENTS))


def test_at_the_year_end_snapshot_the_revolver_from_an_8k_is_not_in_the_filing(hsy):
    lad = mt.ladder(hsy, 47111, date(2026, 2, 18), YEAR_END, str(INSTRUMENTS))
    assert lad.as_of == YEAR_END and lad.form == "10-K" and lad.buckets[0].label == "rest of FY2025"
    assert lad.buckets[1].principal == 500 * M  # FY2026: the August 2026 note
    assert lad.commitment is None and lad.headroom is None and lad.draws_label == "no revolver"


def test_a_note_past_its_maturity_with_principal_is_refused(hsy, tmp_path):
    def unpaid(r):
        if (r["instrument_id"], r["as_of"]) == ("hsy-note-2026-2300", "2026-09-27"):
            r["amount"] = "500000000"
        return r

    with pytest.raises(ValueError, match="past its maturity 2026-08-15"):
        mt.ladder(hsy, 47111, NOV, YEAR_END, str(edited(tmp_path, unpaid)))


def test_a_snapshot_from_two_filings_is_refused():
    frame = pd.DataFrame({"kind": ["note", "note"], "as_of": [YEAR_END, YEAR_END], "accession": ["A", "B"]})
    filing = quarterly.Filing("A", "10-K", YEAR_END, None)
    with pytest.raises(ValueError, match="not one filing"):
        mt.snapshots(frame, {"A": filing, "B": filing})


@pytest.mark.parametrize(("d", "end", "fy"), [
    (date(2026, 12, 31), date(2025, 12, 31), 2026), (date(2027, 1, 1), date(2025, 12, 31), 2027),
    (date(2026, 6, 30), date(2025, 6, 30), 2026), (date(2026, 7, 1), date(2025, 6, 30), 2027),
])  # fmt: skip
def test_fiscal_years_follow_the_companys_year_end(d, end, fy):
    assert mt.fiscal_year(d, end) == fy


def test_the_cli_prints_the_ladder_and_fails_on_a_broken_tie(hsy, tmp_path, capsys):
    path = tmp_path / "store.duckdb"
    load_hsy(db.connect(path)).close()
    args = ["credit", "ladder", "--db", str(path), "--cik", "47111", "--as-of", "2026-11-28", "--windows",
            str(WINDOWS), "--instruments", str(INSTRUMENTS)]  # fmt: skip
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "at 2026-09-27 (10-Q 0001628280-26-068136" in out and "FY2031 and later" in out
    (row,) = [line for line in out.splitlines() if mt.HEADROOM in line]
    assert row.split()[-1] == "1,605.9" and mt.DRAWS_INFERRED in out and "expires 2030-10-21" in out
    assert "ladder_total: pass" in out and "No cumulative funding coverage" in out
    drop = lambda r: None if (r["instrument_id"], r["as_of"]) == ("hsy-st-foreign-bank", "2026-09-27") else r  # noqa: E731
    assert cli.main([*args[:-1], str(edited(tmp_path, drop))]) == cli.EXIT_QA_FAILED
    assert cli.main([*args[:7], "2026-02-17", *args[8:]]) == cli.EXIT_NOT_FOUND
