"""Historical quarterly shares and the proposed seasonality table (slice 3a; Codex LL1-LL3, LL7, D-074)."""

from __future__ import annotations

import csv
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from aegis import cli
from aegis.store import db
from aegis.treasury import seasonality as se

ROOT = Path(__file__).resolve().parents[1]
TABLE = ROOT / se.TABLE
NOV = date(2026, 11, 28)
K = Decimal(1000)


def load_hsy(con):
    """Hershey's 10-K and 10-Q filings from 2021 with acceptance times and the cash-flow facts the lines read."""
    data = json.loads((ROOT / "tests/fixtures/hsy_seasonality_facts.json").read_text())
    con.executemany("INSERT INTO filing VALUES (?, ?, ?, ?, ?, ?)", data["filings"])
    con.executemany("INSERT INTO filing_acceptance VALUES (?, ?, ?, ?, ?, ?)", data["acceptance"])
    con.executemany("INSERT INTO fact VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", data["facts"])
    return con


@pytest.fixture(scope="module")
def hsy():
    con = load_hsy(db.connect())
    yield con
    con.close()


def line_year(s, line, fy):
    (ly,) = [x for x in s.line_years if (x.line, x.fiscal_year) == (line, fy)]
    return ly


def test_hersheys_fy2025_quarters_equal_the_printed_filings(hsy):
    s = se.seasonality(hsy, 47111, NOV)
    assert [fy for fy, _, _ in s.fiscal_years] == [2021, 2022, 2023, 2024, 2025]
    # Printed, $ thousands: CFO 396,682 / 508,898 / 1,350,814 / 2,277,367 and interest paid 38,366 / 92,348 /
    # 156,433 / 195,927 (Q1-Q3 2025 10-Qs, FY2025 10-K), so CFO before interest by quarter:
    ly = line_year(s, "cfo_before_interest", 2025)
    assert [q / K for q in ly.quarters] == [435_048, 166_198, 906_001, 966_047]
    assert [r.accession for r in ly.readings if r.line == "cfo"] == [
        "0000047111-25-000044", "0000047111-25-000112", "0001628280-25-047471", "0001628280-26-008586"]  # fmt: skip
    capex = line_year(s, "capex", 2025)
    assert [q / K for q in capex.quarters] == [-145_527, -85_088, -85_922, -138_085]
    assert round(sum(capex.shares), 12) == 1


def test_the_basis_check_passes_or_is_unchecked_never_silently(hsy):
    s = se.seasonality(hsy, 47111, NOV)
    status = {(r.line, r.column, ly.fiscal_year): r.status for ly in s.line_years for r in ly.readings}
    assert set(status.values()) == {"pass", "unchecked"}
    # Only FY2025's full-year columns lack a later report (the FY2026 10-K is not filed at the cutoff).
    assert {k for k, v in status.items() if v == "unchecked"} == {
        (line, "fy", 2025) for line in ("cfo", "interest_paid", "capex", "dividends", "buybacks")}  # fmt: skip
    assert line_year(s, "cfo_before_interest", 2025).shares is not None  # unchecked is shown, not excluded


def test_a_restated_column_excludes_that_year_and_names_it(tmp_path):
    con = load_hsy(db.connect())
    # The Q3 2026 10-Q's comparative nine months of 2025 restated by $5m.
    con.execute("""UPDATE fact SET value = value + 5000000 WHERE accession = '0001628280-26-068136'
                   AND concept = 'NetCashProvidedByUsedInOperatingActivities' AND period_start = '2025-01-01'
                   AND period_end = '2025-09-28'""")  # fmt: skip
    s = se.seasonality(con, 47111, NOV)
    ly = line_year(s, "cfo_before_interest", 2025)
    assert ly.shares is None and ly.excluded == "restated: cfo 9m"
    (p,) = [p for p in s.proposals if p.line == "cfo_before_interest"]
    assert p.years == (2021, 2022, 2023, 2024) and p.excluded == ((2025, "restated: cfo 9m"),)
    con.close()


def test_a_zero_year_is_excluded_and_named(hsy):
    s = se.seasonality(hsy, 47111, NOV)
    (p,) = [p for p in s.proposals if p.line == "repurchases"]
    assert p.excluded == ((2025, "the full-year amount is zero"),) and p.years == (2021, 2022, 2023, 2024)
    assert abs(p.shares[0] - 0.738320) < 1e-6  # the mean of FY2021-FY2024's first quarters


def test_the_shares_are_point_in_time(hsy):
    # Before the FY2025 10-K (accepted after the close of 2026-02-17): FY2020-FY2024, no reading from a later filing,
    # and FY2024's full-year columns become unchecked (the FY2025 10-K that restates them is not yet available).
    s = se.seasonality(hsy, 47111, date(2026, 2, 17))
    assert [fy for fy, _, _ in s.fiscal_years] == [2020, 2021, 2022, 2023, 2024]
    filed = {
        r[0]: r[3] for r in json.loads((ROOT / "tests/fixtures/hsy_seasonality_facts.json").read_text())["filings"]
    }
    assert max(filed[r.accession] for ly in s.line_years for r in ly.readings) <= "2026-02-17"
    early = {r.status for r in line_year(s, "capex", 2024).readings if r.column == "fy"}
    late = {r.status for r in line_year(se.seasonality(hsy, 47111, NOV), "capex", 2024).readings if r.column == "fy"}
    assert (early, late) == ({"unchecked"}, {"pass"})
    with pytest.raises(ValueError, match="only 0 complete fiscal years"):
        se.seasonality(hsy, 47111, date(2021, 1, 4))


def test_the_curated_table_is_the_proposal_with_guohuans_approvals(hsy):
    rows = se.read_table(TABLE)
    proposed = {r["line"]: r for r in se.proposal_rows(se.seasonality(hsy, 47111, NOV))}
    assert {r.line: tuple(str(x) for x in r.shares) for r in rows if r.line in se.LINES} == {
        line: tuple(r[f"q{i}"] for i in range(1, 5)) for line, r in proposed.items()}  # fmt: skip
    assert all(sum(r.shares) == 1 for r in rows)
    # Guohuan approved three rows after the FY2025 hand check (D-075), not the historical repurchases row, and then
    # the two judgment rows of Codex MM that replace it (D-076).
    assert {r.line: r.approved for r in rows} == {"cfo_before_interest": True, "capex": True, "dividends": True,
                                                  "repurchases": False, "repurchases_program": True,
                                                  "repurchases_offset": True}  # fmt: skip
    assert {r.approved_in for r in rows if r.line in se.JUDGMENT} == {
        "Guohuan 2026-12-04 (slice 3a-iii in chat; D-076)"
    }
    shares = se.require_approved(rows, 47111)  # the historical repurchases row is not used
    assert tuple(shares) == se.ALLOCATED and shares["repurchases_program"] == se.JUDGMENT["repurchases_program"]
    assert shares["repurchases_offset"] == (Decimal("0.25"),) * 4


def write_table(tmp_path: Path, change) -> Path:
    with open(TABLE, newline="") as fh:
        reader = csv.DictReader(fh)
        fields, rows = list(reader.fieldnames), [change(dict(r)) for r in reader]
    path = tmp_path / "seasonality.csv"
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(r for r in rows if r is not None)
    return path


def test_approved_rows_pass_and_a_missing_line_is_refused(tmp_path):
    sign = lambda r: {**r, "approved_by": "Guohuan", "approved_in": "chat", "evidence": "hand check"}  # noqa: E731
    shares = se.require_approved(se.read_table(write_table(tmp_path, sign)), 47111)
    assert set(shares) == set(se.ALLOCATED) and shares["dividends"][0] == Decimal("0.241278")
    drop = lambda r: None if r["line"] == "capex" else sign(r)  # noqa: E731
    with pytest.raises(ValueError, match="missing capex"):
        se.require_approved(se.read_table(write_table(tmp_path, drop)), 47111)
    unsign = lambda r: {**r, "approved_by": ""} if r["line"] == "repurchases_offset" else r  # noqa: E731
    with pytest.raises(ValueError, match=r"awaiting approval: repurchases_offset$"):
        se.require_approved(se.read_table(write_table(tmp_path, unsign)), 47111)


@pytest.mark.parametrize(("change", "message"), [
    (lambda r: {**r, "q4": "0.5"} if r["line"] == "capex" else r, "sum to exactly 1"),
    (lambda r: {**r, "line": "revenue"} if r["line"] == "capex" else r, "unknown line revenue"),
    (lambda r: {**r, "line": "capex"} if r["line"] == "dividends" else r, "listed twice"),
    (lambda r: {**r, "q1": "0.5", "q2": "0.5"} if r["line"] == "repurchases_program" else r, "the approved rule"),
])  # fmt: skip
def test_the_table_refuses_bad_rows(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        se.read_table(write_table(tmp_path, change))


def test_the_cli_prints_the_shares_and_checks_the_table(tmp_path, capsys):
    path = tmp_path / "store.duckdb"
    load_hsy(db.connect(path)).close()
    args = ["liquidity", "seasonality", "--db", str(path), "--cik", "47111", "--as-of", "2026-11-28", "--table",
            str(TABLE), "--detail", "2025"]  # fmt: skip
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    (mean,) = [line for line in out.splitlines() if line.startswith("  mean") and "0.256" in line]
    assert mean.split()[-4:] == ["0.256", "0.149", "0.248", "0.347"]
    assert "95 pass, 5 unchecked (no later report), 0 restated" in out
    assert (
        "matches the filings; approved: cfo_before_interest, capex, dividends, repurchases_program, repurchases_offset"
    ) in out
    assert "not used: repurchases (replaced by repurchases_program and repurchases_offset)" in out
    assert "cfo_before_interest quarters     435.048     166.198     906.001     966.047" in out
    moved = write_table(tmp_path, lambda r: {**r, "q1": "0.256194", "q2": "0.149403"} if r["line"] ==
                        "cfo_before_interest" else r)  # fmt: skip
    assert cli.main([*args[:-3], str(moved)]) == cli.EXIT_QA_FAILED
    assert "differs for cfo_before_interest" in capsys.readouterr().out
    assert cli.main([*args[:7], "2021-01-04", *args[8:]]) == cli.EXIT_NOT_FOUND
