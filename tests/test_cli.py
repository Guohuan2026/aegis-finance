"""`aegis build` end to end on the committed Hershey fixture."""

from pathlib import Path

from aegis import cli
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json"
OVERRIDES = ROOT / "data/curated/overrides.csv"
SUBMISSIONS = ROOT / "tests/fixtures/hsy_submissions_trimmed.json"


def test_build_passes_with_cited_supplements_and_is_rerunnable(tmp_path, capsys):
    args = ["build", "--companyfacts", str(FIXTURE), "--overrides", str(OVERRIDES), "--db", str(tmp_path / "a.duckdb"),
            "--basis", "as_first_reported", "--from-year", "2019"]  # fmt: skip
    assert cli.main(args) == 0
    assert "[as_first_reported] fiscal years 2019-2025: 84/84 checks pass" in capsys.readouterr().out
    assert cli.main(args) == 0  # same snapshot again: no-op load, rows replaced not duplicated
    con = db.connect(tmp_path / "a.duckdb")
    assert con.execute("SELECT count(*) FROM qa_result").fetchone()[0] == 84


def test_build_reports_failures_with_a_distinct_exit_code(tmp_path, capsys):
    args = ["build", "--companyfacts", str(FIXTURE), "--db", str(tmp_path / "b.duckdb"), "--basis",
            "as_first_reported", "--from-year", "2019"]  # fmt: skip
    assert cli.main(args) == cli.EXIT_QA_FAILED
    out = capsys.readouterr().out
    assert "FY2020 cf_statement_internal: fail residual 11,434,000" in out
    assert "FY2021 cf_statement_internal: fail residual -11,434,000" in out
    assert "FY2025 is_operating_income: fail residual 20,594,000" in out


def test_two_clean_builds_give_identical_tables(tmp_path, capsys):
    """Logical reproducibility (G1): canonical, sorted table exports match; DuckDB file bytes are not compared."""
    sums = []
    for name in ("one.duckdb", "two.duckdb"):
        args = ["build", "--companyfacts", str(FIXTURE), "--submissions", str(SUBMISSIONS), "--overrides",
                str(OVERRIDES), "--db", str(tmp_path / name), "--from-year", "2019"]  # fmt: skip
        assert cli.main(args) == 0
        sums.append(db.table_checksums(db.connect(tmp_path / name)))
    assert sums[0] == sums[1]
    assert all(sums[0].values())
