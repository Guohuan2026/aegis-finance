"""WACC mechanics with known answers (M3 increment 6, slice 6b-i; D-093)."""

from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from aegis import cli
from aegis.valuation import wacc

NOV = date(2026, 11, 28)
ROWS = [
    {"input_id": "erp", "value": "0.045", "unit": "ratio", "published": "2026-01-05"},
    {"input_id": "beta_unlevered", "value": "0.6", "unit": "x", "published": "2026-01-05"},
    {"input_id": "target_debt_to_equity", "value": "0.25", "unit": "x", "published": "2026-01-05"},
    {"input_id": "marginal_tax_rate", "value": "0.25", "unit": "ratio", "published": "2026-01-05"},
]


def write(path: Path, rows, fields=wacc.FIELDS) -> Path:
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({"source": "a cited source", "approved_by": "test", "note": "", **r})
    return path


def test_relevered_beta_known_answer():
    assert wacc.relever(0.8, 0.5, 0.21) == pytest.approx(0.8 * (1 + 0.79 * 0.5))  # 1.116
    assert wacc.relever(0.8, 0.0, 0.21) == 0.8  # no debt, no relevering


def test_wacc_known_answers():
    w = wacc.compute(0.04, 0.05, 1.0, 0.0, 0.25, 0.06)  # all equity: WACC is the cost of equity
    assert (w.ke, w.wacc, w.debt_weight) == (pytest.approx(0.09), pytest.approx(0.09), 0.0)
    w = wacc.compute(0.04, 0.05, 1.0, 1.0, 0.25, 0.06)  # half debt
    assert w.beta_levered == pytest.approx(1.75) and w.ke == pytest.approx(0.1275)
    assert (w.debt_weight, w.equity_weight) == (pytest.approx(0.5), pytest.approx(0.5))
    assert w.kd_after_tax == pytest.approx(0.045) and w.wacc == pytest.approx(0.08625)
    w = wacc.compute(0.0491, 0.045, 0.6, 0.25, 0.25, 0.0602)  # the demo inputs at Hershey's rates
    assert w.beta_levered == pytest.approx(0.7125) and w.ke == pytest.approx(0.0491 + 0.7125 * 0.045)
    assert w.wacc == pytest.approx(0.8 * (0.0491 + 0.7125 * 0.045) + 0.2 * 0.0602 * 0.75)


def test_the_latest_row_published_by_the_cutoff_is_read(tmp_path):
    later = {"input_id": "erp", "value": "0.06", "unit": "ratio", "published": "2026-12-01"}
    older = {"input_id": "erp", "value": "0.05", "unit": "ratio", "published": "2025-01-05"}
    got = wacc.read_inputs(NOV, write(tmp_path / "v.csv", [older, *ROWS, later]))
    assert got["erp"].value == 0.045 and got["erp"].published == date(2026, 1, 5)  # December's is not yet published
    assert wacc.read_inputs(date(2026, 12, 1), tmp_path / "v.csv")["erp"].value == 0.06
    with pytest.raises(ValueError, match="no beta_unlevered, erp, marginal_tax_rate, target_debt_to_equity"):
        wacc.read_inputs(date(2025, 12, 31), write(tmp_path / "w.csv", ROWS))


@pytest.mark.parametrize(("change", "message"), [
    ({"value": "0.2"}, r"erp 0\.2 ratio is not a ratio in \[0\.0, 0\.15\]"),
    ({"value": "nan"}, "is not a ratio"),
    ({"unit": "percent"}, "is not a ratio"),
    ({"source": " "}, "needs its source and who approved it"),
    ({"approved_by": ""}, "needs its source and who approved it"),
    ({"input_id": "cost_of_equity"}, "unknown input 'cost_of_equity'"),
    ({"published": "soon"}, "Invalid isoformat"),
])  # fmt: skip
def test_a_bad_input_row_is_refused(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        wacc.read_inputs(NOV, write(tmp_path / "v.csv", [{**ROWS[0], **change}, *ROWS[1:]]))


def test_a_doubled_row_wrong_columns_a_ragged_row_or_no_table_is_refused(tmp_path):
    with pytest.raises(ValueError, match="two erp rows published on 2026-01-05"):
        wacc.read_inputs(NOV, write(tmp_path / "a.csv", [*ROWS, ROWS[0]]))
    with pytest.raises(ValueError, match="columns must be"):
        wacc.read_inputs(NOV, write(tmp_path / "b.csv", ROWS, (*wacc.FIELDS, "extra")))
    path = write(tmp_path / "c.csv", ROWS)
    path.write_text(path.read_text() + "erp,0.05,ratio,s,2026-02-01,test,,extra\n")
    with pytest.raises(ValueError, match="wrong number of fields"):
        wacc.read_inputs(NOV, path)
    with pytest.raises(ValueError, match="does not exist yet"):
        wacc.read_inputs(NOV, tmp_path / "none.csv")


def latest(rf=4.91, kd=6.02, units="Percent") -> pd.DataFrame:
    return pd.DataFrame({"series_id": ["DGS10", "HQMCB10YR"], "units": [units, units], "value": [rf, kd],
                         "obs_date": [pd.Timestamp("2026-11-24"), pd.Timestamp("2026-10-01")]})  # fmt: skip


def test_market_rates_are_decimals_with_their_dates():
    r = wacc.market_rates(latest())
    assert r["DGS10"] == (pytest.approx(0.0491), date(2026, 11, 24)) and r["HQMCB10YR"][0] == pytest.approx(0.0602)
    with pytest.raises(ValueError, match="no HQMCB10YR observation"):
        wacc.market_rates(latest().iloc[:1])
    with pytest.raises(ValueError, match="no DGS10 observation in percent"):
        wacc.market_rates(latest(units="Index"))


def notes() -> pd.DataFrame:
    rows = [("a", date(2026, 6, 28), "acc-q2", 2.0, 100e6), ("b", date(2026, 6, 28), "acc-q2", 4.0, 300e6),
            ("a", date(2026, 9, 27), "acc-q3", 2.0, 100e6), ("b", date(2026, 9, 27), "acc-q3", 4.0, 100e6),
            ("rev", date(2026, 9, 27), "acc-q3", 5.0, 50e6)]  # fmt: skip
    f = pd.DataFrame(rows, columns=["instrument_id", "as_of", "accession", "coupon_pct", "amount"])
    f["coupon_pct"], f["amount"] = f.coupon_pct.map(Decimal), f.amount.map(lambda a: Decimal(str(a)))
    f["kind"], f["cik"] = ["note", "note", "note", "note", "revolver"], 47111
    return f


def test_the_weighted_coupon_uses_the_latest_usable_snapshot():
    assert wacc.weighted_coupon(notes(), 47111, {"acc-q2", "acc-q3"}) == (pytest.approx(0.03), date(2026, 9, 27),
                                                                         pytest.approx(200.0))  # fmt: skip
    # The third-quarter filing not yet accepted: the second quarter's notes, (2 x 100 + 4 x 300) / 400 = 3.5%.
    assert wacc.weighted_coupon(notes(), 47111, {"acc-q2"})[:2] == (pytest.approx(0.035), date(2026, 6, 28))
    assert wacc.weighted_coupon(notes(), 47111, set()) is None
    assert wacc.weighted_coupon(notes(), 1, {"acc-q3"}) is None


def test_the_cli_prints_each_input_with_its_source(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli.macro, "latest_values", lambda con, as_of, series: latest())
    monkeypatch.setattr(cli.debt, "read_instruments", lambda path: notes())
    monkeypatch.setattr(cli, "_usable_accessions", lambda con, accessions, as_of: {"acc-q3"})
    base = ["value", "wacc", "--db", str(tmp_path / "s.duckdb"), "--cik", "47111", "--as-of", "2026-11-28"]
    assert cli.main([*base, "--inputs", str(write(tmp_path / "v.csv", ROWS))]) == 0
    out = capsys.readouterr().out
    assert "risk-free rate        4.91%  DGS10 observed 2026-11-24" in out and "relevered beta         0.71" in out
    assert "a cited source, published 2026-01-05; approved by test" in out and "WACC                  7.40%" in out
    assert "a proxy, not Hershey's own yield" in out and "weighted coupon of 3.00% (historical, not an input)" in out
    assert cli.main([*base, "--inputs", str(tmp_path / "none.csv")]) == cli.EXIT_NOT_FOUND
    assert "no WACC: " in capsys.readouterr().err
    monkeypatch.setattr(cli.macro, "latest_values", lambda con, as_of, series: latest().iloc[:1])
    assert cli.main([*base, "--inputs", str(tmp_path / "v.csv")]) == cli.EXIT_NOT_FOUND


def test_the_cited_inputs_and_hersheys_wacc():
    """6b-ii (D-094): Damodaran's January 2026 data, read with Guohuan's approval; WACC at the cutoff's rates."""
    got = wacc.read_inputs(NOV, Path(__file__).resolve().parents[1] / wacc.INPUTS)
    cited = {"erp": 0.0423, "beta_unlevered": 0.47, "target_debt_to_equity": 0.4373, "marginal_tax_rate": 0.27}
    assert {k: v.value for k, v in got.items()} == cited
    assert all(v.source.startswith("Damodaran, ") and v.published <= NOV for v in got.values())
    assert all(v.approved_by == "Claude, under Guohuan's standing instruction" for v in got.values())
    w = wacc.compute(0.0491, 0.0423, 0.47, 0.4373, 0.27, 0.0602)
    beta = 0.47 * (1 + 0.73 * 0.4373)
    assert w.beta_levered == pytest.approx(beta) and w.ke == pytest.approx(0.0491 + beta * 0.0423)
    assert w.wacc == pytest.approx(0.0658, abs=5e-5)  # 6.58%
    with pytest.raises(ValueError, match="published on or before 2026-01-15"):
        wacc.read_inputs(date(2026, 1, 15), Path(__file__).resolve().parents[1] / wacc.INPUTS)
