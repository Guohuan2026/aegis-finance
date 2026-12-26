"""Rolling four-quarter covenant coverage at each forecast quarter end (slice 3c; CC5, D-079)."""

from __future__ import annotations

import csv
import dataclasses
import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from aegis import cli
from aegis.credit import quarterly
from aegis.store import db
from aegis.treasury import coverage as cv
from aegis.treasury import liquidity as lq
from tests.test_treasury_liquidity import INSTRUMENTS, NOV, RUN_ID, TABLE, YEARS, load_hsy, publish

PRETAX = (2082.6, 2169.1, 2276.4, 2374.8, 2473.1)  # the base run's pre-tax income, $m
INTEREST_NET = (-210.0, -213.5, -199.6, -198.0, -199.9)
# The Q3 2026 10-Q, nine months to 2026-09-27 (§17.4, Guohuan's hand check): net income 1,473.584, tax 475.394,
# interest expense net 148.456, capitalized interest 7.055; no adjustment lies inside 2026.
PTI_9M = 1473.584 + 475.394 + 148.456
CIE_9M = 148.456 + 7.055
CAPITALIZED = 9.301 / 4  # the four quarters to 2026-09-27, held


@pytest.fixture(scope="module")
def hsy():
    con = load_hsy(db.connect())
    yield con
    con.close()


def with_pretax(root: Path, pretax=PRETAX) -> Path:
    """Add the run's pre-tax income to a synthetic run and re-sign its forecast file."""
    folder = root / "runs" / RUN_ID
    with open(folder / "model.forecast.csv", "a", newline="") as fh:
        rows = (["IS", "pretax_income", y, v] for y, v in zip(YEARS, pretax, strict=True))
        csv.writer(fh, lineterminator="\n").writerows(rows)
    record = json.loads((folder / "model.run.json").read_text())
    record["sidecars"]["forecast"]["sha256"] = hashlib.sha256((folder / "model.forecast.csv").read_bytes()).hexdigest()
    (folder / "model.run.json").write_text(json.dumps(record))
    return root


def run(hsy, tmp_path, cutoff=NOV, pretax=PRETAX) -> tuple[lq.Schedule, cv.Coverage]:
    root = with_pretax(publish(tmp_path, as_of=cutoff), pretax)
    s = lq.schedule(hsy, 47111, cutoff, root, TABLE, INSTRUMENTS)
    return s, cv.coverage(hsy, 47111, s)


def window(c, end):
    (w,) = [w for w in c.windows if w.end == end]
    return w


def test_the_actual_quarters_are_the_printed_nine_months(hsy, tmp_path):
    _, c = run(hsy, tmp_path)
    actual = [b for b in c.blocks if b.kind == "actual"]
    assert [b.end for b in actual] == [date(2026, 3, 29), date(2026, 6, 28), date(2026, 9, 27)]
    assert sum(b.pti for b in actual) == pytest.approx(PTI_9M) and sum(b.cie for b in actual) == pytest.approx(CIE_9M)
    # The anchor is the reviewed four quarters to the snapshot (§17.4).
    assert float(c.actual.pti_usd) / 1e6 == pytest.approx(2521.444) and c.actual.compliance == "pass"
    assert c.capitalized_per_quarter == pytest.approx(CAPITALIZED)


def test_the_stub_and_the_first_window_reconcile_to_the_run(hsy, tmp_path):
    s, c = run(hsy, tmp_path)
    stub = next(b for b in c.blocks if b.kind == "stub")
    assert stub.pti == pytest.approx(2082.6 + 210.0 - PTI_9M)
    assert stub.cie == pytest.approx(s.quarters[0].interest + CAPITALIZED)
    first = c.windows[0]
    assert first.end == date(2026, 12, 31) and first.pti == pytest.approx(2082.6 + 210.0)  # the run's FY2026 PTI
    assert first.cie == pytest.approx(CIE_9M + s.quarters[0].interest + CAPITALIZED)


def test_modelled_years_split_evenly_and_full_years_equal_the_run(hsy, tmp_path):
    s, c = run(hsy, tmp_path)
    q1 = next(b for b in c.blocks if b.label == "Q1 FY2027")
    assert q1.pti == pytest.approx((2169.1 + 213.5) / 4)
    fy27 = window(c, date(2027, 12, 31))
    assert fy27.pti == pytest.approx(2169.1 + 213.5)
    assert fy27.cie == pytest.approx(sum(q.interest for q in s.quarters if q.fiscal_year == 2027) + 9.301)
    # A mid-year window: actual Q2-Q3 2026, the stub and Q1 2027.
    assert window(c, date(2027, 3, 31)).blocks == ("Q2 FY2026 (actual)", "Q3 FY2026 (actual)", "Q4 FY2026 (stub)",
                                                   "Q1 FY2027")  # fmt: skip
    assert len(c.windows) == 17 and c.windows[-1].end == date(2030, 12, 31)


def test_the_test_at_two_times_interest_by_hand():
    at = cv.Window(date(2027, 3, 31), (), 200.0, 100.0)
    assert (at.ratio, at.outcome, at.headroom, at.decline) == (2.0, "pass", 0.0, 0.0)
    below = cv.Window(date(2027, 3, 31), (), 199.99, 100.0)
    assert below.outcome == "fail" and below.decline is None and below.headroom == pytest.approx(-0.01)
    none = cv.Window(date(2027, 3, 31), (), 50.0, 0.0)
    assert (none.ratio, none.outcome, none.headroom) == (None, "indeterminate", None)
    loss = cv.Window(date(2027, 3, 31), (), -10.0, 5.0)
    assert loss.outcome == "fail" and loss.decline is None


def test_a_weak_run_breaches_in_the_model_and_is_the_tightest(hsy, tmp_path):
    _, c = run(hsy, tmp_path, pretax=(2082.6, 200.0, 2276.4, 2374.8, 2473.1))
    fy27 = window(c, date(2027, 12, 31))
    assert fy27.outcome == "fail" and c.tightest.end == date(2027, 12, 31)


def test_the_coverage_is_point_in_time_and_needs_a_one_quarter_stub(hsy, tmp_path):
    root = with_pretax(publish(tmp_path, as_of=date(2026, 8, 15)))
    s = lq.schedule(hsy, 47111, date(2026, 8, 15), root, TABLE, INSTRUMENTS)
    with pytest.raises(ValueError, match="spans more than one quarter"):
        cv.coverage(hsy, 47111, s)


def test_unapproved_quarters_are_refused(hsy, tmp_path, monkeypatch):
    real = quarterly.read_quarter_windows
    drop = date(2026, 3, 29)
    monkeypatch.setattr(quarterly, "read_quarter_windows", lambda path=quarterly.QUARTER_WINDOWS: {
        k: dataclasses.replace(v, period_ends=v.period_ends - {drop}) for k, v in real(path).items()})  # fmt: skip
    with pytest.raises(ValueError, match=r"not approved .*2026-03-29"):
        cv.actual_ytd(hsy, 47111, NOV, date(2026, 3, 29), ())


def test_the_cli_prints_the_windows(tmp_path, capsys):
    path = tmp_path / "store.duckdb"
    load_hsy(db.connect(path)).close()
    root = with_pretax(publish(tmp_path / "out"))
    args = ["liquidity", "covenant", "--db", str(path), "--cik", "47111", "--as-of", "2026-11-28", "--run-root",
            str(root), "--table", str(TABLE), "--instruments", INSTRUMENTS]  # fmt: skip
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "modelled estimate, not a compliance conclusion" in out and f"run {RUN_ID}" in out
    assert "four quarters to 2026-09-27 (actual, covenant calculator): PTI 2,521.4, CIE 205.8, ratio 12.25" in out
    (row,) = [line for line in out.splitlines() if line.strip().startswith("2026-12-31") and "modelled" in line]
    assert row.split()[1] == "2,292.6"
    assert "Tightest window: four quarters to " in out
