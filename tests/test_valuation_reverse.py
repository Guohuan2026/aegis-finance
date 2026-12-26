"""The reverse DCF (M3 increment 7, slice 7c; D-101). Synthetic prices only (TT5 A); the engine stands in as in the
6e grid tests."""

from __future__ import annotations

import csv
from datetime import date, datetime

import pytest

from aegis import cli, runlog
from aegis.credit import metrics as cm
from aegis.valuation import dcf, solver
from aegis.valuation import grids as vg
from aegis.valuation import price as vp
from aegis.valuation import reverse_dcf as rv
from tests.test_valuation_bridge import NOV, bridge_setup  # noqa: F401 (a fixture, used by name)
from tests.test_valuation_dcf import SEP, setup  # noqa: F401 (a fixture, used by name)
from tests.test_valuation_grids import BASE, KE, W, bs, margin_setup, per_share  # noqa: F401 (fixtures, by name)

PRICE_DAY = date(2026, 11, 25)


@pytest.fixture
def ms(request):
    return request.getfixturevalue("margin_setup")


def a_price(day=PRICE_DAY, close=150.0) -> vp.Price:
    return vp.Price(47111, day, close, "USD", "common", "Synthetic", "test", "tester", datetime(2026, 11, 25, 18))


def write_price(path, day: date, close: float):
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(vp.FIELDS)
        w.writerow([47111, day.isoformat(), repr(close), "USD", "common", "Synthetic test source", "test ref", "tester",
                    f"{day.isoformat()}T18:00:00-05:00"])  # fmt: skip
    return path


def test_the_price_date_must_lie_between_the_valuation_date_and_the_cutoff():
    rv.require_price_date(a_price(SEP), SEP, NOV)
    rv.require_price_date(a_price(NOV), SEP, NOV)
    with pytest.raises(ValueError, match="dated 2026-09-25, before the valuation date 2026-09-27"):
        rv.require_price_date(a_price(date(2026, 9, 25)), SEP, NOV)
    with pytest.raises(ValueError, match="dated 2026-11-30, after the cutoff 2026-11-28"):
        rv.require_price_date(a_price(date(2026, 11, 30)), SEP, NOV)


def test_the_roll_is_the_bridge_roll():
    assert rv.rolled(100.0, SEP, SEP, KE) == 100.0
    assert rv.rolled(100.0, SEP, PRICE_DAY, KE) == pytest.approx(100.0 * (1 + KE) ** (59 / 365))
    assert dcf.DAYS == 365.0


def test_the_roll_subtracts_each_dividend_ex_in_between_carried_to_the_price_date():
    oct15, nov25 = date(2026, 10, 15), date(2026, 11, 25)
    divs = (rv.Dividend(date(2026, 9, 27), 9.0, "s", SEP), rv.Dividend(oct15, 1.5, "s", SEP),
            rv.Dividend(nov25, 2.0, "s", SEP), rv.Dividend(date(2026, 11, 26), 7.0, "s", SEP))  # fmt: skip
    carried = 100.0 * (1 + KE) ** (59 / 365) - 1.5 * (1 + KE) ** (41 / 365) - 2.0  # 9.0 is ex on the day, 7.0 after
    assert rv.rolled(100.0, SEP, PRICE_DAY, KE, divs) == pytest.approx(carried)
    assert rv.between(divs, SEP, PRICE_DAY) == divs[1:3]


def test_dividends_are_cited_rows_for_the_priced_share_public_by_the_cutoff(tmp_path):
    row = (47111, "common", "2026-11-14", "1.37", "USD", "2026-10-29")
    got = rv.read_dividends(47111, a_price(), write_dividends(tmp_path / "d.csv", [
        row, (47111, "class_b", "2026-11-14", "1.25", "USD", "2026-10-29"), (12345, "common", "2026-11-14", "9", "USD",
        "2026-10-29"), (47111, "common", "2026-11-26", "1.37", "USD", "2026-12-20")]))  # fmt: skip
    assert got == (rv.Dividend(date(2026, 11, 14), 1.37, "synthetic 8-K", date(2026, 10, 29)),)
    cases = (((47111, "common", "2026-11-14", "1.37", "CAD", "2026-10-29"), "in CAD, the close in USD"),
             ((47111, "common", "2026-11-14", "0", "USD", "2026-10-29"), "must be positive"),
             ((47111, "common", "2026-11-14", "1.37", "USD", "2026-11-15"), "after its ex date"))  # fmt: skip
    for bad, message in cases:
        with pytest.raises(ValueError, match=message):
            rv.read_dividends(47111, a_price(), write_dividends(tmp_path / "d.csv", [bad]))
    with pytest.raises(ValueError, match="two dividends go ex on 2026-11-14"):
        rv.read_dividends(47111, a_price(), write_dividends(tmp_path / "d.csv", [row, row]))
    (tmp_path / "x.csv").write_text("cik,amount\n")
    with pytest.raises(ValueError, match="columns must be"):
        rv.read_dividends(47111, a_price(), tmp_path / "x.csv")


def test_the_cli_subtracts_a_cited_dividend(ms, capsys, tmp_path):
    s, ex = ms, date(2026, 11, 2)
    close = target(s, 0.0123, 0.0) - 1.37 * (1 + KE) ** ((PRICE_DAY - ex).days / 365)
    prices = write_price(tmp_path / "p.csv", PRICE_DAY, close)
    divs = write_dividends(tmp_path / "d.csv", [(47111, "common", ex.isoformat(), "1.37", "USD", "2026-10-20")])
    assert cli.main(reverse_args(s, "gross-margin", prices, divs)) == 0
    out = capsys.readouterr().out
    assert "implied, shift +1.2300 points" in out and "$1.370 ex 2026-11-02 (synthetic 8-K)" in out
    started, _ = runlog.read_log(s["log"])
    assert started["config"]["reverse"]["dividends"] == [{"ex_date": "2026-11-02", "amount": 1.37,
                                                          "source": "synthetic 8-K"}]  # fmt: skip
    bad = write_dividends(tmp_path / "bad.csv", [(47111, "common", ex.isoformat(), "1.37", "USD", "2026-12-01")])
    assert cli.main(reverse_args(s, "gross-margin", prices, bad)) == cli.EXIT_NOT_FOUND
    assert "no dividends:" in capsys.readouterr().err


def test_a_shift_moves_one_driver_in_every_year_and_zero_is_the_set():
    assert rv.DRIVERS == {"revenue-growth": vg.REVENUE, "gross-margin": vg.MARGIN}
    assert rv.shift(BASE, vg.MARGIN, 0.0) is BASE and rv.shift(BASE, vg.REVENUE, 0.0) is BASE
    values = lambda st, k: next(a.values for a in st.assumptions if a.key == k)  # noqa: E731
    for key, other in ((vg.MARGIN, vg.REVENUE), (vg.REVENUE, vg.MARGIN)):
        moved = rv.shift(BASE, key, 0.0123)
        assert values(moved, key) == tuple(v + 0.0123 for v in values(BASE, key))
        assert values(moved, other) == values(BASE, other)
        assert rv.implied_path(BASE, key, 0.0123) == values(moved, key)
    with pytest.raises(KeyError, match="unknown driver"):
        rv.shift(BASE, "tax_rate", 0.01)


def test_solve_finds_the_shift_that_matches_the_close():
    r = rv.solve(vg.MARGIN, a_price(close=150.0), lambda x: 140.0 + 1000.0 * x)
    assert (r.driver, r.close, r.price_date, r.base_value) == (vg.MARGIN, 150.0, PRICE_DAY, 140.0)
    assert r.solution.status == solver.SOLVED and abs(r.solution.roots[0].x - 0.01) <= solver.TOL / 2
    r = rv.solve(vg.MARGIN, a_price(close=1000.0), lambda x: 140.0 + 1000.0 * x)
    assert r.solution.status == solver.NO_SOLUTION


def write_dividends(path, rows=()):
    """rows: (cik, share_class, ex_date, amount, currency, source_date)."""
    body = "".join(f"{c},{k},{e},{a},{cur},synthetic 8-K,{w},cited,Claude,Claude\n" for c, k, e, a, cur, w in rows)
    path.write_text(",".join(rv.DIVIDEND_FIELDS) + "\n" + body)
    return path


def reverse_args(s: dict, driver: str, prices, dividends=None) -> list[str]:
    dividends = dividends or write_dividends(prices.parent / "no_dividends.csv")
    return ["value", "reverse", "--solve-for", driver, *s["args"][2:], "--prices", str(prices), "--dividends",
            str(dividends)]  # fmt: skip


def target(s: dict, dm: float, dg: float) -> float:
    """The value per share at the price date with the drivers moved, by hand from 6c, 6d and the roll."""
    b = s["b"]
    moved = cm.RunBundle(b.run_id, b.input_hash, b.as_of, b.folder, s["forecast"](vg.shocked_set(BASE, dm, dg)))
    return per_share(moved, W, dcf.TERMINAL_GROWTH) * (1 + KE) ** ((PRICE_DAY - SEP).days / 365)


@pytest.mark.parametrize(("driver", "dm", "dg"), [("gross-margin", 0.0123, 0.0), ("revenue-growth", 0.0, -0.0321)])
def test_the_cli_solves_is_gated_and_logs_the_price_row(ms, capsys, tmp_path, driver, dm, dg):
    s = ms
    close = target(s, dm, dg)
    prices = write_price(tmp_path / "p.csv", PRICE_DAY, close)
    assert cli.main(reverse_args(s, driver, prices)) == 0
    out = capsys.readouterr().out
    shift = dm or dg
    assert f"implied, shift {shift * 100:+.4f} points" in out and "): solved" in out
    assert f"base value ${target(s, 0.0, 0.0):,.2f} a share" in out
    assert "recorded by tester" in out and "not a forecast" in out and "Not investment advice" in out
    assert "not complete" not in out
    started, finished = runlog.read_log(s["log"])
    assert started["command"] == f"value reverse {driver}" and finished["outcome"] == "shown"
    res = finished["result"]  # the figures (10a, D-117)
    assert res["reverse"]["solution"]["status"] == "solved" and res["reverse"]["close"] == close
    (root,) = res["reverse"]["solution"]["roots"]
    assert root["x"] == pytest.approx(shift, abs=1e-6) and res["reverse"]["base_value"] == pytest.approx(
        target(s, 0, 0)
    )
    assert list(res["implied_paths"]) == [f"{root['x']:.10f}"] and len(res["years"]) == 5
    assert started["config"]["price"]["close"] == close and started["config"]["price"]["recorded_by"] == "tester"
    assert started["config"]["price"]["price_date"] == "2026-11-25"
    assert started["config"]["reverse"] == {"method": "D-101", "solve_for": rv.DRIVERS[driver], "low": -0.10,
                                            "high": 0.10, "step": 0.005, "tol": 0.000001, "ftol": 0.005,
                                            "dividends": []}  # fmt: skip
    assert "dividends ex between the valuation date and the close: none cited in" in out


def test_refused_trials_are_shown_and_the_search_marked_incomplete(ms, capsys, tmp_path, monkeypatch):
    s = ms
    real = s["forecast"]
    get = lambda st: next(x for x in st.assumptions if x.key == vg.MARGIN).values[0]  # noqa: E731

    def forecast(moved):
        if get(moved) - get(BASE) > 0.0501:
            raise ValueError("a stand-in refusal")
        return real(moved)

    monkeypatch.setattr(cli.valuation_grids, "forecast_of", forecast)
    prices = write_price(tmp_path / "p.csv", PRICE_DAY, target(s, 0.0123, 0.0))
    assert cli.main(reverse_args(s, "gross-margin", prices)) == 0
    out = capsys.readouterr().out
    assert "implied, shift +1.2300 points" in out
    assert "refused at a shift of +5.5 points: a stand-in refusal" in out and "+10.0 points" in out
    assert "The search is not complete" in out


def test_no_solution_is_said_plainly(ms, capsys, tmp_path):
    prices = write_price(tmp_path / "p.csv", PRICE_DAY, 1_000_000.0)
    assert cli.main(reverse_args(ms, "gross-margin", prices)) == 0
    out = capsys.readouterr().out
    assert "): no solution" in out and "implied" not in out


def test_a_close_before_the_valuation_date_fails_after_the_gate(ms, capsys, tmp_path):
    s = ms
    prices = write_price(tmp_path / "p.csv", date(2026, 9, 25), 150.0)
    assert cli.main(reverse_args(s, "gross-margin", prices)) == cli.EXIT_QA_FAILED
    assert "before the valuation date 2026-09-27" in capsys.readouterr().err
    assert runlog.read_log(s["log"])[-1]["outcome"] == "failed"


def test_no_price_or_no_set_refuses_before_the_gate(ms, capsys, tmp_path):
    s = ms
    assert cli.main(reverse_args(s, "gross-margin", tmp_path / "none.csv")) == cli.EXIT_NOT_FOUND
    assert "no price:" in capsys.readouterr().err and not s["log"].exists()
    args = reverse_args(s, "gross-margin", write_price(tmp_path / "p.csv", PRICE_DAY, 150.0))
    i = args.index("--assumptions")
    assert cli.main(args[:i] + args[i + 2 :]) == cli.EXIT_NOT_FOUND
    assert "--assumptions is required" in capsys.readouterr().err and not s["log"].exists()


def test_a_reprojection_that_differs_from_the_run_is_refused(ms, capsys, tmp_path, monkeypatch):
    s = ms
    monkeypatch.setattr(
        cli.valuation_grids, "forecast_of", lambda moved: {**s["forecast"](moved), ("IS", "revenue", 2027): 2.0}
    )
    prices = write_price(tmp_path / "p.csv", PRICE_DAY, 150.0)
    assert cli.main(reverse_args(s, "gross-margin", prices)) == cli.EXIT_QA_FAILED
    assert "does not reproduce the run" in capsys.readouterr().err
    assert runlog.read_log(s["log"])[-1]["outcome"] == "failed"
