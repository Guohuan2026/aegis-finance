"""Peer trading multiples at the price date (M3 increment 8, slice 8d; D-109)."""

from __future__ import annotations

import csv
from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from aegis import cli
from aegis.valuation import comps_inputs as ci
from aegis.valuation import multiples as mu
from aegis.valuation import price as vpr
from tests.test_valuation_comps_inputs import ALL, CIK, SOURCES, company
from tests.test_valuation_comps_map import build, peers_file, write_map

DAY = date(2026, 11, 27)


def synthetic() -> ci.Inputs:
    return ci.inputs(CIK, *company(*ALL), SOURCES)


def test_the_multiples_of_a_synthetic_peer():
    m = mu.multiples(synthetic(), D("51"), DAY)
    # LTM revenue 4,800, operating income 1,400, D&A 960, EPS 5.10; 1,000 shares, debt 320, no NCI, cash 50
    assert (m.market_value, m.ev, m.ebitda) == (D(51000), D(51270), D(2360))
    assert m.values == {"ev_revenue": D(51270) / D(4800), "ev_ebitda": D(51270) / D(2360), "pe": D(51) / D("5.10")}


def test_a_loss_or_an_ev_that_is_not_positive_is_not_meaningful():
    r = synthetic()
    loss = replace(r, values={**r.values, "operating_income": D(-960), "diluted_eps": D("-0.5")})
    assert mu.multiples(loss, D(51), DAY).values == {"ev_revenue": D(51270) / D(4800), "ev_ebitda": None, "pe": None}
    zero = replace(r, values={**r.values, "operating_income": D(-960), "diluted_eps": D(0)})
    assert (
        mu.multiples(zero, D(51), DAY).values["pe"] is None
        and mu.multiples(zero, D(51), DAY).values["ev_ebitda"] is None
    )
    cashy = replace(r, values={**r.values, "cash": D(60000)})
    assert mu.multiples(cashy, D(51), DAY).values == {"ev_revenue": None, "ev_ebitda": None, "pe": D(51) / D("5.10")}
    nci = replace(r, values={**r.values, "nci": D(30)})
    assert mu.multiples(nci, D(51), DAY).ev == D(51300)


def test_a_failed_peer_or_a_bad_close_is_refused():
    r = synthetic()
    with pytest.raises(ValueError, match="failed the comps QA"):
        mu.multiples(replace(r, checks=(ci.Check("reported:cash", False, "x"),)), D(51), DAY)
    with pytest.raises(ValueError, match="must be positive"):
        mu.multiples(r, D(0), DAY)


def prices(path: Path, rows: list[tuple[int, str, str]]) -> Path:
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(vpr.FIELDS)
        for cik, day, close in rows:
            w.writerow((cik, day, close, "USD", "common", "test", "synthetic", "Guohuan", f"{day}T18:00:00"))
    return path


def test_the_command_needs_a_close_on_the_price_date_for_six_peers(tmp_path, capsys):
    ciks = list(range(1, 9))
    db, peers = build(tmp_path / "p.duckdb", ciks), peers_file(tmp_path / "peers.csv")
    m = write_map(tmp_path / "m.csv", ciks[:7], without={7: "cash"})
    closes = [(c, "2026-11-27", "51") for c in range(1, 7)]
    base = ["value", "multiples", "--db", str(db), "--peers", str(peers), "--map", str(m), "--as-of", "2026-11-27"]
    assert cli.main([*base, "--prices", str(prices(tmp_path / "px.csv", closes))]) == 0
    out = capsys.readouterr().out
    assert out.count("      10.7x      21.7x      10.0x  close by Guohuan") == 6 and "6 of 8 approved peers" in out
    assert "dropped: reported:cash" in out and "dropped: no map rows" in out and "fewer than" not in out
    stale = [*closes[:5], (6, "2026-11-25", "51"), (5, "2026-11-30", "99")]
    assert cli.main([*base, "--prices", str(prices(tmp_path / "px.csv", stale))]) == cli.EXIT_QA_FAILED
    out = capsys.readouterr().out
    assert out.count("no close typed for 2026-11-27") == 1 and "5 of 8" in out and "fewer than 6 peers" in out
    assert "99" not in out.split("note")[1]  # a later close is never used
    assert cli.main([*base, "--prices", str(tmp_path / "none.csv")]) == cli.EXIT_NOT_FOUND
    assert "no multiples:" in capsys.readouterr().err
    assert cli.main([*base[:2], "--db", str(tmp_path / "x.duckdb"), "--as-of", "2026-11-27"]) == cli.EXIT_NOT_FOUND
