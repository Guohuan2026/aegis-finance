"""Valuation grids, WACC x g and gross margin x revenue growth (M3 increment 6, slice 6e; D-097)."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from aegis import cli, runlog
from aegis.credit import metrics as cm
from aegis.model import assumptions
from aegis.model import freeze as fz
from aegis.valuation import bridge as vb
from aegis.valuation import dcf
from aegis.valuation import fcff as vf
from aegis.valuation import grids as vg
from tests.test_valuation_bridge import ACC, NOV, balances, bridge_setup  # noqa: F401 (a fixture, used by name)
from tests.test_valuation_dcf import DEC, SEP, setup  # noqa: F401 (a fixture, used by name)

ROOT = Path(__file__).resolve().parents[1]
BASE = assumptions.load_toml(ROOT / "configs" / "assumptions" / "hsy_base.toml")
W = 0.8 * (0.0491 + 0.7125 * 0.045) + 0.2 * 0.0602 * 0.75  # the illustrative inputs (test_valuation_wacc)
KE = 0.0491 + 0.7125 * 0.045


def test_build_keeps_a_refused_cell_with_its_reason():
    def cell(r, c):
        if c >= r:
            raise ValueError(f"growth {c} must stay below {r}")
        return 100 * r - c

    g = vg.build("x", "WACC", "g", (0.05, 0.03), (0.02, 0.04), cell)
    assert [[x.value for x in row] for row in g.cells] == [[pytest.approx(4.98), pytest.approx(4.96)],
                                                           [pytest.approx(2.98), None]]  # fmt: skip
    assert g.refused == ((0.03, 0.04, "growth 0.04 must stay below 0.03"),)


def test_a_shocked_set_moves_both_drivers_in_every_year_and_zero_steps_leave_the_set():
    assert vg.shocked_set(BASE, 0.0, 0.0) is BASE
    moved = vg.shocked_set(BASE, 0.01, -0.02)
    get = lambda s, k: next(x for x in s.assumptions if x.key == k)  # noqa: E731
    for key, step in ((vg.MARGIN, 0.01), (vg.REVENUE, -0.02)):
        assert get(moved, key).values == pytest.approx([v + step for v in get(BASE, key).values])
        assert get(moved, key).basis == assumptions.PENDING
    assert get(moved, "sga_pct_revenue").values == get(BASE, "sga_pct_revenue").values
    assert moved.set_id != BASE.set_id and vg.shocked_set(BASE, 0.01, 0.0).set_id != moved.set_id
    with pytest.raises(ValueError):
        vg.shocked_set(BASE, 2.0, 0.0)  # a gross margin above 100%


def test_the_forecast_form_and_the_reproduction_check():
    frame = pd.DataFrame({2027: [10.5, 2.0]}, index=["revenue", "cogs"])
    result = SimpleNamespace(income_statement=frame, balance_sheet=frame.iloc[:0], cash_flow=frame.iloc[:0],
                             valve=frame.iloc[:0], debt=pd.DataFrame())  # fmt: skip
    f = vg.forecast_of(result)
    assert f == {("IS", "revenue", 2027): 10.5, ("IS", "cogs", 2027): 2.0}
    vg.require_reproduces(f, dict(f))
    with pytest.raises(ValueError, match=r"does not reproduce the run: \('IS', 'cogs', 2027\) is 2.0 not 2.5 \(1 "):
        vg.require_reproduces(f, {**f, ("IS", "cogs", 2027): 2.5})
    with pytest.raises(ValueError, match="do not have the same lines"):
        vg.require_reproduces(f, {**f, ("IS", "tax", 2027): 1.0})


def per_share(b: cm.RunBundle, wacc: float, growth: float) -> float:
    """The cell by hand from 6c and 6d, with the stand-in schedule's stub (test_valuation_dcf)."""
    years = vf.years(b)
    stub = dcf.stub_cash_flow({"cfo_before_interest": 300.0, "capex": -100.0}, 10.0, years[0].tax_rate)
    d = dcf.value(SEP, DEC, stub, years[1:], wacc, growth, dcf.RONIC, 0.0491)
    other = {y.fiscal_year: b.forecast[("IS", "other_nonoperating", y.fiscal_year)] for y in years}
    shares = vb.read_shares(47111, SEP, ACC, ROOT / vb.SHARES)
    return vb.bridge(d, balances(), shares, vb.nonoperating_value(d, DEC, years[1:], other), 0.25, KE, NOV).per_share


def grid_args(s: dict, name: str) -> list[str]:
    return ["value", "grid", "--grid", name, *s["args"][2:]]


@pytest.fixture
def bs(request):
    return request.getfixturevalue("bridge_setup")


def test_the_wacc_growth_grid_is_gated_logged_and_matches_each_cell(bs, capsys):
    s = bs
    assert cli.main(grid_args(s, "wacc-growth")) == cli.EXIT_QA_FAILED
    assert "refused by the valuation gate" in capsys.readouterr().err and not s["log"].exists()
    fz.freeze(s["base"], "f", "Claude", "test", s["ledger"], now=datetime(2026, 12, 8, tzinfo=UTC))
    assert cli.main(grid_args(s, "wacc-growth")) == 0
    out = capsys.readouterr().out
    lines = {ln.split()[0]: ln.split()[1:] for ln in out.splitlines() if ln.startswith("  ") and "%" in ln[:12]}
    for step in vg.WACC_STEPS:
        row = lines[f"{W + step:.2%}"]
        assert row == [f"{per_share(s['b'], W + step, g):,.2f}" for g in vg.GROWTHS]
    started, finished = runlog.read_log(s["log"])
    assert started["command"] == "value grid wacc-growth" and finished["outcome"] == "shown"
    cells = finished["result"]["grid"]["cells"]  # the grid's figures (10a, D-117)
    assert [c["value"] for c in cells[0]] == [
        pytest.approx(per_share(s["b"], W + vg.WACC_STEPS[0], g)) for g in vg.GROWTHS
    ]
    assert started["config"]["grid"] == {"name": "wacc-growth", "method": "D-097", "wacc_steps": list(vg.WACC_STEPS),
                                         "growths": list(vg.GROWTHS)}  # fmt: skip
    assert "Not investment advice" in out


@pytest.fixture
def margin_setup(bs, monkeypatch):
    """The engine stands in: a moved set's margin and growth steps shift EBIT by 100 and 50 $m a point."""
    s = bs
    get = lambda st, k: next(x for x in st.assumptions if x.key == k).values[0]  # noqa: E731

    def forecast(moved) -> dict:
        dm, dg = get(moved, vg.MARGIN) - get(BASE, vg.MARGIN), get(moved, vg.REVENUE) - get(BASE, vg.REVENUE)
        f = dict(s["b"].forecast)
        for y in (2026, 2027, 2028):
            f[("IS", "operating_income", y)] += 10_000 * dm + 5_000 * dg
        return f

    model = SimpleNamespace(result=BASE, aset=BASE, history=None, schedule=None, authorized=None)
    monkeypatch.setattr(cli, "_run_model", lambda args, command: model)
    monkeypatch.setattr(cli.engine, "project", lambda history, moved, schedule, authorization: moved)
    monkeypatch.setattr(cli.valuation_grids, "forecast_of", forecast)
    fz.freeze(s["base"], "f", "Claude", "test", s["ledger"])
    s["forecast"], s["model"] = forecast, model
    return s


def test_the_margin_growth_grid_reprojects_each_cell(margin_setup, capsys):
    s = margin_setup
    assert cli.main(grid_args(s, "margin-growth")) == 0
    out = capsys.readouterr().out
    rows = [ln.split() for ln in out.splitlines() if re.match(r"  [+-]\d", ln)]
    assert len(rows) == 5 and rows[2][0] == "+0.0%"
    b = s["b"]
    for (label, *cells), dm in zip(rows, vg.MARGIN_STEPS, strict=True):
        assert label == f"{dm:+.1%}"
        for text, dg in zip(cells, vg.REVENUE_STEPS, strict=True):
            moved = cm.RunBundle(b.run_id, b.input_hash, b.as_of, b.folder, s["forecast"](vg.shocked_set(BASE, dm, dg)))
            assert text == f"{per_share(moved, W, dcf.TERMINAL_GROWTH):,.2f}"
    assert rows[2][3] == f"{per_share(b, W, dcf.TERMINAL_GROWTH):,.2f}"  # the centre is the bridge's value
    started = runlog.read_log(s["log"])[0]
    assert started["command"] == "value grid margin-growth"
    assert started["config"]["grid"]["gross_margin_steps"] == list(vg.MARGIN_STEPS)


def test_a_reprojection_that_differs_from_the_run_is_refused_and_logged(margin_setup, capsys, monkeypatch):
    s = margin_setup
    tampered = lambda moved: {**s["forecast"](moved), ("IS", "revenue", 2027): 2.0}  # noqa: E731
    monkeypatch.setattr(cli.valuation_grids, "forecast_of", tampered)
    assert cli.main(grid_args(s, "margin-growth")) == cli.EXIT_QA_FAILED
    assert "does not reproduce the run" in capsys.readouterr().err
    assert runlog.read_log(s["log"])[-1]["outcome"] == "failed"


def test_a_grid_needs_the_frozen_set(bs, capsys):
    args = grid_args(bs, "wacc-growth")
    i = args.index("--assumptions")
    assert cli.main(args[:i] + args[i + 2 :]) == cli.EXIT_NOT_FOUND
    assert "--assumptions is required" in capsys.readouterr().err


def test_the_grid_steps_are_the_ones_recorded_in_d097():
    assert vg.WACC_STEPS == (-0.01, -0.005, 0.0, 0.005, 0.01) and vg.GROWTHS == (0.015, 0.02, 0.025, 0.03, 0.035)
    assert vg.MARGIN_STEPS == vg.REVENUE_STEPS == (-0.02, -0.01, 0.0, 0.01, 0.02)
    assert vg.NAMES == ("wacc-growth", "margin-growth")
