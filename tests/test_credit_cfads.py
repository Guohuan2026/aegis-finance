"""Corporate CFADS, debt service and DSCR (slice 2d-i; Codex GG4 amend A, JJ, D-071)."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from aegis import cli
from aegis.credit import cfads as cf
from aegis.credit import metrics as cm
from aegis.model import history as hist
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / cm.POLICY
WINDOWS = ROOT / hist.WINDOWS
NOV = date(2026, 11, 28)
SCHEDULE = cf.SCHEDULE_CONCEPT


def store(*schedules: tuple[str, str, str, int]):
    """An empty store with the given (accession, filed, period_end, $ thousands) schedule facts, each its own 10-K."""
    con = db.connect()
    for n, (accession, filed, end, thousands) in enumerate(schedules):
        con.execute("INSERT OR IGNORE INTO filing VALUES (?, ?, ?, ?, ?, ?)", [accession, 1, "10-K", filed, 2024, "FY"])
        con.execute("INSERT INTO fact VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [f"f{n}", 1, "us-gaap", SCHEDULE, "USD", thousands * 1000, None, end, accession, "10-K", filed,
                     2024, "FY", None, "s"])  # fmt: skip
    return con


def history(interest_paid: float | None = 40.0, cutoff: date = NOV) -> hist.History:
    values = {("cfo", 2025): 500.0, ("capex", 2025): -100.0, ("ltd_issued", 2025): 300.0,
              ("ltd_repaid", 2025): -205.0, ("short_term_debt", 2024): 50.0}  # fmt: skip
    if interest_paid is not None:
        values[("interest_paid", 2025)] = interest_paid
    return hist.History(1, cutoff, f"as_of:{cutoff}", (2025,), values, {2025: date(2025, 12, 31)}, {})


def one(con, h: hist.History) -> cf.CfadsYear:
    (y,) = cf.history_years(con, h, cm.read_policy(POLICY))
    return y


def test_cfads_debt_service_and_dscr_by_hand():
    y = one(store(("A1", "2025-02-18", "2024-12-31", 200_000)), history())
    assert y.cfads == pytest.approx(500 + 40 - 100) and y.debt_service == pytest.approx(40 + 200)
    assert y.dscr.value == pytest.approx(440 / 240) and y.dscr.metric_id == "dscr" and y.basis == cm.HISTORY
    assert y.source == "maturity schedule at 2024-12-31, A1" and y.notes == ()
    # Refinancing and short-term debt are memo lines, never in the ratio (JJ3).
    assert y.memo == {"ltd_issued": 300.0, "ltd_repaid": -205.0, "opening_short_term_debt": 50.0}


def test_a_year_with_nothing_scheduled_still_has_a_dscr_on_interest_alone():
    y = one(store(("A1", "2025-02-18", "2024-12-31", 0)), history())
    assert y.principal == 0.0 and y.dscr.value == pytest.approx(440 / 40)


def test_no_debt_service_is_not_meaningful():
    y = one(store(("A1", "2025-02-18", "2024-12-31", 0)), history(interest_paid=0.0))
    assert y.debt_service == 0.0 and (y.dscr.value, y.dscr.note) == (None, cm.NOT_MEANINGFUL)


def test_without_a_schedule_debt_service_is_not_available():
    y = one(store(), history())
    assert y.cfads == pytest.approx(440) and y.principal is None and y.debt_service is None
    assert (y.dscr.value, y.dscr.note) == (None, cm.NOT_AVAILABLE)
    assert y.notes == ("FY2025: no tagged maturity schedule at 2024-12-31 in a 10-K available at 2026-11-28, so debt "
                       "service and DSCR are not available",)  # fmt: skip


def test_without_interest_paid_cfads_is_not_available():
    y = one(store(("A1", "2025-02-18", "2024-12-31", 200_000)), history(interest_paid=None))
    assert y.cfads is None and y.debt_service is None and y.dscr.note == cm.NOT_AVAILABLE
    assert y.notes[0].startswith("FY2025: no interest paid is reported")


def test_a_schedule_filed_after_the_cutoff_does_not_count():
    con = store(("A1", "2025-02-18", "2024-12-31", 200_000))
    assert cf.schedule(con, 1, date(2024, 12, 31), date(2025, 2, 18)) is None  # no acceptance time: the next day
    assert cf.schedule(con, 1, date(2024, 12, 31), date(2025, 2, 19)).principal == pytest.approx(200)


def test_the_latest_available_filing_wins_and_a_disagreement_is_named():
    con = store(("A1", "2025-02-18", "2024-12-31", 200_000), ("A2", "2025-05-01", "2024-12-31", 210_000))
    s = cf.schedule(con, 1, date(2024, 12, 31), NOV)
    assert (s.principal, s.accession) == (pytest.approx(210), "A2")
    assert s.notes == ("earlier filings state 200.000 (A1); used 210.000 from A2, the latest available",)
    assert cf.schedule(con, 1, date(2024, 12, 31), date(2025, 3, 1)).accession == "A1"  # A2 not yet filed


def test_a_schedule_for_another_date_or_quarterly_form_is_not_used():
    con = store(("A1", "2025-02-18", "2023-12-31", 200_000))
    con.execute("INSERT INTO filing VALUES ('Q1', 1, '10-Q', '2025-05-01', 2025, 'Q1')")
    con.execute("INSERT INTO fact VALUES ('q', 1, 'us-gaap', ?, 'USD', 9e8, NULL, '2024-12-31', 'Q1', '10-Q', "
                "'2025-05-01', 2025, 'Q1', NULL, 's')", [SCHEDULE])  # fmt: skip
    assert cf.schedule(con, 1, date(2024, 12, 31), NOV) is None


def test_the_policy_must_have_a_cfads_row():
    with pytest.raises(ValueError, match="no cfads rows"):
        cf.cfads_policy(cm.table_policy(cm.read_policy(POLICY)))


def load_hsy(con):
    """Hershey's trimmed companyfacts and submissions, plus every 10-K's tagged maturity schedule from FY2018."""
    db.load_companyfacts(con, ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json")
    db.load_submissions(con, ROOT / "tests/fixtures/hsy_submissions_trimmed.json")
    db.load_overrides(con, ROOT / "data/curated/overrides.csv")
    data = json.loads((ROOT / "tests/fixtures/hsy_schedule_facts.json").read_text())
    con.executemany("INSERT OR IGNORE INTO filing VALUES (?, ?, ?, ?, ?, ?)", data["filings"])
    con.executemany("INSERT OR IGNORE INTO filing_acceptance VALUES (?, ?, ?, ?, ?, ?)", data["acceptance"])
    con.executemany("INSERT OR IGNORE INTO fact VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", data["facts"])
    return con


@pytest.fixture(scope="module")
def hsy():
    con = load_hsy(db.connect())
    yield con
    con.close()


def test_hersheys_history_equals_the_printed_10ks(hsy):
    h = hist.load_history(hsy, 47111, NOV, WINDOWS)
    years = {y.fiscal_year: y for y in cf.history_years(hsy, h, cm.read_policy(POLICY))}
    assert sorted(years) == list(range(2019, 2026)) and all(y.notes == () for y in years.values())
    # Printed, $ thousands: CFO, interest paid (supplemental), capex; the FY2024 10-K's schedule, next twelve months.
    y = years[2025]
    assert y.cfads == pytest.approx((2_277_367 + 195_927 - 454_622) / 1000)
    assert y.debt_service == pytest.approx((195_927 + 600_000) / 1000)
    assert round(y.dscr.value, 2) == 2.54 and y.source == "maturity schedule at 2024-12-31, 0000047111-25-000014"
    # FY2019's opening schedule is the FY2018 10-K's, outside the approved window (JJ3): nothing due in 2019.
    assert years[2019].principal == 0.0 and years[2019].source.endswith("0000047111-19-000010")
    assert years[2019].memo["opening_short_term_debt"] is None  # FY2018 is not an approved history year
    principal = [years[y].principal for y in range(2019, 2026)]
    assert principal == pytest.approx([0, 700, 434.715, 0, 750, 300, 600])
    assert [round(years[y].dscr.value, 2) for y in range(2019, 2026)] == [11.36, 1.66, 3.05, 14.72, 1.88, 4.39, 2.54]


def test_hersheys_history_is_point_in_time(hsy):
    # Before the FY2025 10-K (filed 2026-02-17 after the close): FY2025 is not a history year.
    h = hist.load_history(hsy, 47111, date(2026, 2, 17), WINDOWS)
    years = {y.fiscal_year: y for y in cf.history_years(hsy, h, cm.read_policy(POLICY))}
    assert max(years) == 2024 and years[2024].principal == 300.0


INPUT_HASH = "cd" * 32
RUN_ID = "20261202T000000.000000Z-" + INPUT_HASH[:12]
LINES = {("IS", "operating_income"): 200.0, ("CF", "cfo"): 300.0, ("CF", "capex"): -50.0,
         ("IS", "interest_expense_notes"): -20.0, ("IS", "interest_expense_short_term"): -5.0,
         ("VALVE", "principal_due_gross"): 125.0, ("VALVE", "refinanced_or_rolled"): 100.0,
         ("VALVE", "debt_due"): 25.0, ("CF", "ltd_issued"): 100.0, ("CF", "ltd_repaid"): -100.0}  # fmt: skip


def publish(root: Path) -> Path:
    """A synthetic verified base run with one forecast year (2026)."""
    folder = root / "runs" / RUN_ID
    folder.mkdir(parents=True)
    with open(folder / "model.forecast.csv", "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["group", "line", "fiscal_year", "value"])
        for (g, line), v in LINES.items():
            w.writerow([g, line, 2026, v])
    sha = hashlib.sha256((folder / "model.forecast.csv").read_bytes()).hexdigest()
    record = {"run_id": RUN_ID, "input_hash": INPUT_HASH, "cik": 47111, "as_of": "2026-11-28", "scenario": "base",
              "status": "approved", "draft": False, "publication": "verified", "validation": {"status": "passed"},
              "sidecars": {"forecast": {"file": "model.forecast.csv", "sha256": sha, "rows": len(LINES)}}}  # fmt: skip
    (folder / "model.run.json").write_text(json.dumps(record))
    (root / "current.json").write_text(json.dumps({"run_id": RUN_ID, "run": f"runs/{RUN_ID}"}))
    return root


def test_forecast_uses_modelled_interest_and_the_gross_principal_due(tmp_path):
    (y,) = cf.forecast_years(cm.resolve_run(publish(tmp_path), 47111, NOV), cm.read_policy(POLICY))
    assert y.interest == pytest.approx(25) and y.cfads == pytest.approx(300 + 25 - 50)
    # JJ4 B: the gross principal due, before refinancing; the refinanced part and the rest are memo lines (JJ5 B).
    assert y.principal == pytest.approx(125) and y.debt_service == pytest.approx(150)
    assert y.dscr.value == pytest.approx(275 / 150) and y.basis == f"modelled, run {RUN_ID}"
    assert y.memo["refinanced_or_rolled"] == 100.0 and y.memo["not_refinanced"] == 25.0


def test_the_cli_prints_history_and_the_modelled_years(hsy, tmp_path, capsys):
    path = tmp_path / "store.duckdb"
    load_hsy(db.connect(path)).close()
    args = ["credit", "cfads", "--db", str(path), "--cik", "47111", "--as-of", "2026-11-28", "--windows",
            str(WINDOWS), "--policy", str(POLICY), "--run-root", str(publish(tmp_path / "out"))]  # fmt: skip
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "FY2019-FY2025: reported history" in out and f"FY2026-FY2026: modelled, run {RUN_ID}" in out
    assert "corporate CFADS (not project finance)" in out and "DSCR is gross, before refinancing" in out
    (row,) = [line for line in out.splitlines() if line.strip().startswith("CFADS / debt service (DSCR)")]
    assert row.split()[-2:] == ["2.54", "1.83"]
    assert "FY2019 principal: maturity schedule at 2018-12-31, 0000047111-19-000010" in out
    assert "a proxy for cash interest" in out and "a broader scope than history" in out


def test_the_metrics_table_leaves_the_dscr_to_its_own_command(hsy, tmp_path, capsys):
    path = tmp_path / "store.duckdb"
    load_hsy(db.connect(path)).close()
    args = ["credit", "metrics", "--db", str(path), "--cik", "47111", "--as-of", "2026-11-28", "--windows",
            str(WINDOWS), "--policy", str(POLICY), "--run-root", str(tmp_path / "none")]  # fmt: skip
    assert cli.main(args) == 0
    assert "DSCR" not in capsys.readouterr().out
