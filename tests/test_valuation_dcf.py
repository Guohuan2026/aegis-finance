"""The DCF to enterprise value through the valuation gate (M3 increment 6, slice 6c; D-095)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from aegis import cli, runlog
from aegis.credit import metrics as cm
from aegis.model import assumptions
from aegis.model import freeze as fz
from aegis.valuation import dcf
from aegis.valuation import fcff as vf
from tests.test_runlog import make_run
from tests.test_valuation_fcff import bundle, lines
from tests.test_valuation_wacc import ROWS, latest, write

ROOT = Path(__file__).resolve().parents[1]
SEP, DEC = date(2026, 9, 27), date(2026, 12, 31)


def year(y: int, fcff_value: float, nopat: float = 1000.0, ebit: float = 1250.0) -> vf.Year:
    return vf.Year(y, ebit, 0.2, nopat, 100.0, 20.0, 0.0, -150.0, 0.0, fcff_value)


def test_gordon_and_mid_year_by_hand():
    # Valuation at a fiscal year end (no stub time): one year of 100 at t = 0.5, then the terminal value at t = 1.
    d = dcf.value(DEC, DEC, 0.0, (year(2027, 100.0, nopat=200.0),), 0.10, 0.02, 0.10, 0.05)
    assert d.flows[1].years == 0.5 and d.flows[1].present_value == pytest.approx(100 / 1.1**0.5)
    terminal = 200.0 * 1.02 * (1 - 0.02 / 0.10)  # 163.2: growth paid for by reinvestment at RONIC
    assert d.terminal_cash_flow == pytest.approx(terminal) and d.terminal_value == pytest.approx(terminal / 0.08)
    assert d.terminal_present_value == pytest.approx(terminal / 0.08 / 1.1)
    assert d.enterprise_value == pytest.approx(100 / 1.1**0.5 + terminal / 0.08 / 1.1)
    assert d.implied_ebitda_multiple == pytest.approx(terminal / 0.08 / 1370.0)  # EBITDA 1250 + 100 + 20
    # With RONIC = WACC, growth creates no value: the terminal value is next year's NOPAT / WACC whatever g is.
    for g in (0.0, 0.01, 0.03):
        d = dcf.value(DEC, DEC, 0.0, (year(2027, 0.0, nopat=200.0),), 0.10, g, 0.10, 0.05)
        assert d.terminal_value == pytest.approx(200.0 * (1 + g) / 0.10)


def test_the_stub_shifts_every_later_year():
    d = dcf.value(SEP, DEC, 50.0, (year(2027, 100.0), year(2028, 110.0)), 0.08, 0.02, 0.12, 0.05)
    stub = 95 / 365
    assert [round(f.years, 6) for f in d.flows] == [round(stub / 2, 6), round(stub + 0.5, 6), round(stub + 1.5, 6)]
    assert d.flows[0].present_value == pytest.approx(50.0 * 1.08 ** -(stub / 2))
    assert d.terminal_present_value == pytest.approx(d.terminal_value * 1.08 ** -(stub + 2))
    assert d.terminal_share == pytest.approx(d.terminal_present_value / d.enterprise_value)
    assert d.flows[0].label == "stub 2026-09-27 to 2026-12-31" and d.flows[2].label == "FY2028"


def test_the_stub_cash_flow_removes_the_interest_tax_saving():
    assert dcf.stub_cash_flow({"cfo_before_interest": 397.8, "capex": -349.4}, 50.0, 0.2) == pytest.approx(38.4)


@pytest.mark.parametrize(("args", "message"), [
    ({"growth": 0.06}, r"exceeds the cap 5\.00%"),
    ({"growth": 0.05, "wacc": 0.05}, "must stay below WACC"),
    ({"growth": 0.04, "ronic": 0.04}, "must stay below WACC 8.00% and RONIC 4.00%"),
    ({"ronic": 0.0}, "must be positive"),
    ({"years": ()}, "no forecast years"),
    ({"stub_end": date(2027, 12, 31)}, "not within one year"),
])  # fmt: skip
def test_impossible_terminal_assumptions_are_refused(args, message):
    kw = {"valuation_date": SEP, "stub_end": DEC, "stub_flow": 0.0, "years": (year(2027, 100.0),), "wacc": 0.08,
          "growth": 0.02, "ronic": 0.12, "cap": 0.05, **args}  # fmt: skip
    with pytest.raises(ValueError, match=message):
        dcf.value(**kw)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    base = assumptions.load_toml(ROOT / "configs" / "assumptions" / "hsy_base.toml")
    folder, repo = make_run(tmp_path, base)
    b = bundle(lines(2026), lines(2027), lines(2028, ebit=1100.0))
    b = cm.RunBundle(b.run_id, b.input_hash, b.as_of, folder, b.forecast)
    quarter = SimpleNamespace(fiscal_year=2026, end=DEC, interest=10.0,
                              flows={"cfo_before_interest": 300.0, "capex": -100.0})  # fmt: skip
    monkeypatch.setattr(cli.credit_metrics, "resolve_run", lambda root, cik, as_of: b)
    monkeypatch.setattr(cli.macro, "latest_values", lambda con, as_of, series: latest())
    monkeypatch.setattr(cli.treasury_liquidity, "schedule", lambda *a: SimpleNamespace(as_of=SEP, quarters=(quarter,)))
    monkeypatch.chdir(repo)  # the gate checks the run's pinned tables relative to here
    log, ledger = tmp_path / "log.jsonl", tmp_path / "frozen.csv"
    args = ["value", "dcf", "--db", str(tmp_path / "s.duckdb"), "--cik", "47111", "--as-of", "2026-11-28",
            "--assumptions", str(ROOT / "configs/assumptions/hsy_base.toml"), "--run-root", str(tmp_path),
            "--inputs", str(write(tmp_path / "v.csv", ROWS)),
            "--table", str(ROOT / "data/curated/quarterly_seasonality.csv"),
            "--log", str(log), "--ledger", str(ledger)]  # fmt: skip
    return {"base": base, "b": b, "log": log, "ledger": ledger, "args": args}


def test_the_cli_is_refused_until_the_set_is_frozen_and_logs_before_it_shows(setup, capsys):
    assert cli.main(setup["args"]) == cli.EXIT_QA_FAILED
    assert "refused by the valuation gate: set 45040ec5934d" in capsys.readouterr().err
    assert not setup["log"].exists()
    fz.freeze(setup["base"], "f", "Claude", "test", setup["ledger"], now=datetime(2026, 12, 8, tzinfo=UTC))
    assert cli.main(setup["args"]) == 0
    out = capsys.readouterr().out
    years = vf.years(setup["b"])
    w = 0.8 * (0.0491 + 0.7125 * 0.045) + 0.2 * 0.0602 * 0.75  # the illustrative inputs (test_valuation_wacc)
    stub = dcf.stub_cash_flow({"cfo_before_interest": 300.0, "capex": -100.0}, 10.0, years[0].tax_rate)
    d = dcf.value(SEP, DEC, stub, years[1:], w, dcf.TERMINAL_GROWTH, dcf.RONIC, 0.0491)
    assert f"enterprise value {d.enterprise_value:,.1f} $m at 2026-09-27" in out
    assert "set 45040ec5934d frozen 2026-12-08T00:00:00+00:00" in out and "Not investment advice" in out
    started, finished = runlog.read_log(setup["log"])
    assert finished["outcome"] == "shown" and started["config"]["terminal_growth"] == dcf.TERMINAL_GROWTH
    assert finished["result"]["dcf"]["enterprise_value"] == d.enterprise_value  # the figure itself (10a, D-117)
    assert runlog.result_of(finished["entry_id"], setup["log"])["result"] == runlog.plain({"dcf": d})
    assert (
        started["config"]["valuation_date"] == "2026-09-27"
        and started["approved_assumption_hash"] == setup["base"].set_id
    )


def test_a_changed_growth_is_a_revision_and_an_impossible_one_is_logged_as_failed(setup, capsys):
    fz.freeze(setup["base"], "f", "Claude", "test", setup["ledger"])
    assert cli.main(setup["args"]) == 0
    capsys.readouterr()
    assert cli.main([*setup["args"], "--terminal-growth", "0.03"]) == cli.EXIT_QA_FAILED
    assert "a revision needs a stated reason" in capsys.readouterr().err
    assert cli.main([*setup["args"], "--terminal-growth", "0.03", "--revision-reason", "growth view"]) == 0
    assert "(revision: growth view)" in capsys.readouterr().out
    assert (
        cli.main([*setup["args"], "--terminal-growth", "0.06", "--revision-reason", "too high"]) == cli.EXIT_QA_FAILED
    )
    assert "exceeds the cap 4.91%" in capsys.readouterr().err
    last = runlog.read_log(setup["log"])[-1]
    assert last["event"] == "finished" and last["outcome"] == "failed" and "exceeds the cap" in last["error"]
    assert json.loads(setup["log"].read_text().splitlines()[-2])["revision_reason"] == "too high"
