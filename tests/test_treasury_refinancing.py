"""Refinancing at stressed coupons and the covenant effect (slice 4d-ii; D-087)."""

from __future__ import annotations

import dataclasses
from datetime import date
from pathlib import Path

import pytest

from aegis import cli
from aegis.store import db
from aegis.treasury import coverage as cv
from aegis.treasury import liquidity as lq
from aegis.treasury import refinancing as rf
from tests import test_treasury_liquidity as tlq
from tests.test_named_runs import DOWNSIDE, NOTE, kept
from tests.test_treasury_coverage import with_pretax

NOV = date(2026, 11, 28)


@pytest.fixture(scope="module")
def hsy():
    con = tlq.load_hsy(db.connect())
    yield con
    con.close()


def built(hsy, root: Path) -> tuple[lq.Schedule, cv.Coverage]:
    s = lq.schedule(hsy, 47111, NOV, with_pretax(tlq.publish(root)), tlq.TABLE, tlq.INSTRUMENTS)
    return s, cv.coverage(hsy, 47111, s)


def test_the_refinanced_notes_are_the_schedules_at_the_runs_coupon(hsy, tmp_path):
    s, _ = built(hsy, tmp_path)
    notes = rf.refinanced(s)
    paid = [p for p in s.payments if p.instrument not in rf.NOT_NOTES and p.refinanced > 0]
    assert [(r.instrument, r.when, r.principal) for r in notes] == [(p.instrument, p.when, p.refinanced) for p in paid]
    assert notes and all(r.coupon == tlq.RATE for r in notes)  # the synthetic run's refinance_coupon
    # Bank borrowings rolled and revolver draws refinanced are short-term, not notes: never in the table.
    rolled = (lq.Payment(date(2027, 12, 31), "bank borrowings", 50.0, 50.0, 0.0),
              lq.Payment(date(2030, 10, 21), "commercial paper and revolver draws", 900.0, 400.0, 0.0))  # fmt: skip
    wider = dataclasses.replace(s, payments=(*s.payments, *rolled))
    assert rf.refinanced(wider) == notes


def test_a_note_counts_from_its_maturity_for_the_rest_of_the_year():
    r = rf.Refinanced("n", date(2028, 2, 24), 500.0, 0.05)
    assert (rf.outstanding(r, 2027), rf.outstanding(r, 2029)) == (0.0, 1.0)
    assert rf.outstanding(r, 2028) == pytest.approx(311 / 365)  # 2028-02-24 to 2028-12-31


def test_each_year_by_hand(hsy, tmp_path):
    s, c = built(hsy, tmp_path)
    notes = rf.refinanced(s)
    years = {y.fiscal_year: y for y in rf.table(s, c)}
    w = next(w for w in c.windows if w.end == date(2028, 12, 31))
    y = years[2028]
    exposure = sum(r.principal * rf.outstanding(r, 2028) for r in notes)
    assert (y.pti, y.cie) == (w.pti, w.cie) and y.exposure == pytest.approx(exposure)
    assert y.run_interest == pytest.approx(exposure * tlq.RATE)
    assert y.added[200] == pytest.approx(exposure * 0.02)
    assert y.ratio(200) == pytest.approx(w.pti / (w.cie + exposure * 0.02))  # PTI adds interest back (§17.2)
    assert y.ratio() == pytest.approx(w.ratio)
    at = y.cie + y.exposure * y.breakeven_bp / 10_000
    assert y.pti / at == pytest.approx(cv.THRESHOLD)  # the breakeven brings the ratio to exactly 2.0
    assert years[2026].exposure == 0 and years[2026].breakeven_bp is None
    assert sorted(years) == list(tlq.YEARS)


def test_a_year_that_already_fails_has_no_room():
    y = rf.Year(2028, 100.0, 5.0, 300.0, 200.0, {100: 1.0})
    assert y.breakeven_bp == pytest.approx((300 / 2 - 200) / 100 * 10_000) and y.breakeven_bp < 0
    assert rf.Year(2028, 100.0, 5.0, 300.0, 0.0, {}).ratio() is None


@pytest.fixture
def store(tmp_path) -> Path:
    path = tmp_path / "store.duckdb"
    tlq.load_hsy(db.connect(path)).close()
    return path


def test_the_cli_prints_the_notes_the_years_and_the_breakeven(store, tmp_path, capsys):
    base = ["liquidity", "refinancing", "--db", str(store), "--cik", "47111", "--as-of", "2026-11-28", "--table",
            str(tlq.TABLE), "--instruments", tlq.INSTRUMENTS]  # fmt: skip
    assert cli.main([*base, "--run-root", str(with_pretax(tlq.publish(tmp_path / "base")))]) == 0
    out = capsys.readouterr().out
    assert "+300bp ratio" in out and " pts" in out and "FY2026" in out
    assert f"2028-02-24  {'hsy-note-2028-4550':<28}{500.0:>9,.1f} at {tlq.RATE:.2%}" in out
    down = kept(with_pretax(tlq.publish(tmp_path / "down")), tlq.RUN_ID, **DOWNSIDE)
    assert cli.main([*base, "--run", str(down), "--add-bp", "50"]) == 0
    out = capsys.readouterr().out
    assert NOTE in out and "+50bp ratio" in out and "+300bp" not in out
