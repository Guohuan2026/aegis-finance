"""Free cash flow to the firm from a verified run (M3 increment 6, slice 6a; D-091)."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from aegis import cli
from aegis.credit import metrics as cm
from aegis.valuation import fcff
from tests import test_credit_metrics as tcm
from tests.test_named_runs import DOWNSIDE, NOTE, kept

NOV = date(2026, 11, 28)


def lines(y: int, ebit=1000.0, t=0.2, interest=-50.0, other=-30.0, wc=(-10.0, -20.0, 5.0, 8.0, 2.0), imp=0.0):
    """One consistent forecast year: tax = t x pre-tax, and CFO built from net income as the engine does."""
    pretax = ebit + interest + other  # impairments sit inside EBIT
    tax = t * pretax
    ni = pretax - tax
    dep, amort, sbc, capex = 300.0, 40.0, 25.0, -350.0
    f = {("IS", "operating_income"): ebit, ("IS", "pretax_income"): pretax, ("IS", "income_tax"): -tax,
         ("IS", "interest_net"): interest, ("IS", "other_nonoperating"): other, ("CF", "depreciation"): dep,
         ("CF", "amortization"): amort, ("CF", "stock_comp"): sbc, ("CF", "capex"): capex,
         ("CF", "impairment_goodwill"): imp, ("CF", "impairment_intangibles"): 0.0,
         ("CF", "impairment_ppe"): 0.0}  # fmt: skip
    f |= dict(zip([("CF", k) for k in fcff.WORKING_CAPITAL], wc, strict=True))
    f[("CF", "cfo")] = ni + dep + amort + imp + sbc + sum(wc)
    return {(g, k, y): v for (g, k), v in f.items()}


def bundle(*years: dict) -> cm.RunBundle:
    forecast = {k: v for y in years for k, v in y.items()}
    forecast |= {("IS", "revenue", y): 1.0 for (_, _, y) in forecast}
    return cm.RunBundle("r", "h", NOV, Path("."), forecast)


def test_fcff_by_hand():
    (r,) = fcff.years(bundle(lines(2027)))
    # pre-tax 920, tax 184, so t = 20%; NOPAT 800; + 300 + 40 - 350 + (-10 - 20 + 5 + 8 + 2) = 775
    assert r.tax_rate == pytest.approx(0.2) and r.nopat == pytest.approx(800.0)
    assert r.working_capital == pytest.approx(-15.0) and r.fcff == pytest.approx(775.0)
    assert (r.depreciation, r.amortization, r.capex, r.impairments) == (300.0, 40.0, -350.0, 0.0)


@pytest.mark.parametrize("kw", [{}, {"t": 0.25, "interest": -120.0}, {"imp": 75.0, "ebit": 900.0},
                                {"other": 60.0, "wc": (30.0, -5.0, 0.0, -9.0, 1.0)}])  # fmt: skip
def test_fcff_reconciles_to_cash_from_operations(kw):
    """An independent route: CFO + capex - stock comp - (net interest + other non-operating) x (1 - t)."""
    y = lines(2028, **kw)
    (r,) = fcff.years(bundle(y))
    t = r.tax_rate
    other = (y[("IS", "interest_net", 2028)] + y[("IS", "other_nonoperating", 2028)]) * (1 - t)
    expected = y[("CF", "cfo", 2028)] + y[("CF", "capex", 2028)] - y[("CF", "stock_comp", 2028)] - other
    assert r.fcff == pytest.approx(expected)


def test_every_forecast_year_in_order_and_a_loss_year_refused():
    rows = fcff.years(bundle(lines(2027), lines(2026, ebit=500.0)))
    assert [r.fiscal_year for r in rows] == [2026, 2027]
    with pytest.raises(ValueError, match=r"FY2027: pre-tax income -10\.0 is not positive"):
        fcff.years(bundle(lines(2027, ebit=70.0)))  # 70 - 50 - 30 = -10


def write_run(root: Path) -> Path:
    """A synthetic published run whose forecast file holds two consistent years, re-signed."""
    tcm.publish(root)
    folder = root / "runs" / tcm.RUN_ID
    rows = [(g, k, y, v) for y in (2026, 2027) for (g, k, _), v in lines(y).items()]
    rows += [("IS", "revenue", y, 1.0) for y in (2026, 2027)]
    with open(folder / "model.forecast.csv", "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["group", "line", "fiscal_year", "value"])
        w.writerows(rows)
    record = json.loads((folder / "model.run.json").read_text())
    record["sidecars"]["forecast"]["sha256"] = hashlib.sha256((folder / "model.forecast.csv").read_bytes()).hexdigest()
    (folder / "model.run.json").write_text(json.dumps(record))
    return root


def test_the_cli_prints_each_year_and_the_named_runs_label(tmp_path, capsys):
    base = ["value", "fcff", "--cik", "47111", "--as-of", "2026-11-28"]
    assert cli.main([*base, "--run-root", str(write_run(tmp_path / "base"))]) == 0
    out = capsys.readouterr().out
    assert f"modelled, run {tcm.RUN_ID} ($m; a cash flow, not a value)" in out
    assert "  FY2027" in out and f"{775.0:>12,.1f}" in out and "20.00%" in out and "§21.1" in out
    down = kept(write_run(tmp_path / "down"), tcm.RUN_ID, **DOWNSIDE)
    assert cli.main([*base, "--run", str(down)]) == 0
    assert NOTE in capsys.readouterr().out
    draft = kept(write_run(tmp_path / "draft"), tcm.RUN_ID, **{**DOWNSIDE, "status": "draft"})
    assert cli.main([*base, "--run", str(draft)]) == cli.EXIT_NOT_FOUND
    assert "no FCFF: " in capsys.readouterr().err
