"""Slice 4e: own-history target leverage and signed net-debt headroom (Codex PPP; D-153)."""

from __future__ import annotations

import argparse
import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from aegis import cli
from aegis.treasury import inputs as tin
from aegis.treasury import leverage as tle
from tests.test_treasury_funding import M, extract, val
from tests.test_treasury_inputs import universe  # noqa: F401 (the faked gate fixture)


def year_of(fye: date, *values, ebit=100, da=20, ltd=200, cash=60, prior=None):
    """One 10-K: EBITDA = ebit + da; net debt = 30 short-term + 69 current LTD + ltd - (cash + 20 investments)."""
    got = extract(val("operating_income", ebit), val("depreciation_and_amortization", da),
                  val("long_term_debt_noncurrent", ltd), val("cash", cash), *values)  # fmt: skip
    got.fiscal_year_end = fye
    if prior is not None:  # the prior-year comparatives this 10-K shows (the fixed lines unless overridden)
        prior = {"short_term_borrowings": 30, "current_long_term_debt": 69, "short_term_investments": 20, **prior}
    for key, amount in (prior or {}).items():
        got.values.append(val(key, amount, offset=-1))
    return got


Y25, Y24, Y23 = date(2025, 12, 31), date(2024, 12, 31), date(2023, 12, 31)


def three(**kw):
    """Three consistent 10-Ks, newest first: net debt 219 each year over EBITDA 120 / 120 / 140."""
    newest = year_of(Y25, prior=kw.get("prior", {"operating_income": 100, "depreciation_and_amortization": 20,
                                                 "long_term_debt_noncurrent": 180, "cash": 40}))  # fmt: skip
    middle = year_of(Y24, ltd=180, cash=40, prior={"operating_income": 110, "depreciation_and_amortization": 30,
                                                   "long_term_debt_noncurrent": 220, "cash": 80})  # fmt: skip
    oldest = year_of(Y23, ebit=110, da=30, ltd=220, cash=80)
    return [newest, middle, oldest]


def money(x):
    return None if x.value is None else x.value / M


def test_each_year_from_its_own_10k_and_the_own_median():
    lev = tle.leverage(three())
    ys = dict(lev.years)
    assert [fy for fy, _ in lev.years] == ["2025-12-31", "2024-12-31", "2023-12-31"]
    assert money(ys["2025-12-31"]["ebitda"]) == 120 and money(ys["2025-12-31"]["net_debt"]) == 219
    assert money(ys["2024-12-31"]["net_debt"]) == 219 and money(ys["2023-12-31"]["ebitda"]) == 140
    ratios = [ys[fy]["ratio"].value for fy in ("2025-12-31", "2024-12-31", "2023-12-31")]
    assert lev["median_ratio"].value == sorted(ratios)[1]
    assert lev["comparability"].value == 3


def test_the_target_grid_and_signed_headroom():
    lev = tle.leverage(three())
    med = lev["median_ratio"].value
    for step, tag in ((-1, "-1.0x"), (Decimal("-0.5"), "-0.5x"), (0, "+0.0x"), (Decimal("0.5"), "+0.5x"), (1, "+1.0x")):
        assert lev[f"target_{tag}"].value == med + step
        assert lev[f"net_debt_headroom_{tag}"].value == (med + step) * 120 * M - 219 * M
    assert "not borrowing capacity" in lev["net_debt_headroom_+0.0x"].source


def test_net_cash_keeps_a_negative_ratio_and_negative_targets():
    rich = [year_of(Y25, cash=500, prior={"operating_income": 100, "depreciation_and_amortization": 20,
                                          "long_term_debt_noncurrent": 200, "cash": 500}),
            year_of(Y24, cash=500, prior={"operating_income": 100, "depreciation_and_amortization": 20,
                                          "long_term_debt_noncurrent": 200, "cash": 500}),
            year_of(Y23, cash=500)]  # fmt: skip
    lev = tle.leverage(rich)
    assert lev["median_ratio"].value < 0 and lev["target_-1.0x"].value < -1


def test_fcf_less_dividends_is_shown_apart():
    lev = tle.leverage(three())
    assert money(lev["fcf_less_dividends"]) == 150 - 200 - 40
    assert all(lev[f"net_debt_headroom_{t}"].value != lev["fcf_less_dividends"].value for t in ("+0.0x",))


def test_absent_lines_are_never_zero_and_lease_scope_must_match():
    no_stb = tle.year(year_of(Y25, val("short_term_borrowings", None, "absent")))
    assert no_stb["net_debt"].value is None and "short_term_borrowings: absent" in no_stb["net_debt"].why
    leases = tle.year(year_of(Y25, val("long_term_debt_noncurrent", None, "other_measure"),
                              val("long_term_debt_and_leases_noncurrent", 250)))  # fmt: skip
    assert leases["net_debt"].value is None and "current maturities including finance leases" in leases["net_debt"].why
    matched = tle.year(year_of(Y25, val("long_term_debt_noncurrent", None, "other_measure"),
                               val("long_term_debt_and_leases_noncurrent", 250),
                               val("current_long_term_debt_and_leases", 75)))  # fmt: skip
    assert money(matched["net_debt"]) == 30 + 75 + 250 - 80
    scheduled = tle.year(year_of(Y25, val("maturity_year_1", 500)))  # scheduled principal is not a carrying amount
    assert money(scheduled["current_debt"]) == 30 + 69


def test_a_debtcurrent_line_is_a_labelled_proxy_and_cp_follows_its_own_line():
    line = tle.year(year_of(Y25, val("debt_current", 120)))
    assert money(line["current_debt"]) == 120 and line["current_debt"].proxy and line["ratio"].proxy
    cp = tle.year(year_of(Y25, val("commercial_paper", 10)))
    assert money(cp["current_debt"]) == 30 + 10 + 69
    standing = tle.year(year_of(Y25, val("short_term_borrowings", None, "other_measure"), val("commercial_paper", 10)))
    assert money(standing["current_debt"]) == 10 + 69


def test_restricted_cash_never_counts():
    y = tle.year(year_of(Y25, val("cash", None, "other_measure")))
    assert y["net_debt"].value is None and "usable_cash" in y["net_debt"].why


def test_a_restated_comparative_is_a_break_that_withholds_the_median():
    years = three(prior={"operating_income": 90, "depreciation_and_amortization": 20,
                         "long_term_debt_noncurrent": 180, "cash": 40})  # fmt: skip
    lev = tle.leverage(years)
    assert lev["comparability"].value is None and "operating_income: 2024-12-31 filed" in lev["comparability"].why
    assert lev["median_ratio"].value is None and lev["median_ratio"].why.startswith("comparability break")
    assert lev["net_debt_headroom_+0.0x"].value is None
    one_side = three()
    one_side[0].values = [v for v in one_side[0].values if not (v.measure == "cash" and v.offset == -1)]
    assert "cash: usable in only one" in tle.leverage(one_side)["comparability"].why


def test_rounding_is_not_a_break():
    years = three()
    years[0].values = [tin.Value(v.measure, v.offset, v.start, v.end, v.status,
                                 v.value + Decimal(400_000) if (v.measure, v.offset) == ("operating_income", -1)
                                 else v.value, v.concept, -6 if v.offset == -1 else v.decimals, v.caption, v.detail)
                       for v in years[0].values]  # fmt: skip
    assert tle.leverage(years)["comparability"].value == 3


def test_fewer_than_three_years_a_missing_year_or_nonpositive_ebitda():
    two = tle.leverage(three()[:2])
    assert two["median_ratio"].value is None and "2 of 3" in two["median_ratio"].why
    loss = three()
    loss[2] = year_of(Y23, ebit=-50, da=20, ltd=220, cash=80)
    gone = tle.leverage(loss)
    assert gone["median_ratio"].value is None and "EBITDA is not positive" in gone["median_ratio"].why
    assert len(gone.years) == 3 and gone.years[2][1]["ratio"].value is None  # kept, with its reason
    dup = tle.leverage([three()[0], three()[0], *three()[1:]])
    assert len(dup.years) == 3  # one fiscal year counted once


def test_one_filing_suppresses_the_median_and_grid():
    lev = tle.leverage(three(), one_filing=True)
    assert lev["median_ratio"].value is None and "one year only" in lev["median_ratio"].why
    assert lev["target_+0.0x"].value is None


def test_csv_rows_give_each_year_with_its_own_accession():
    years = three()
    for g, acc in zip(years, ("A-25", "A-24", "A-23"), strict=True):
        g.accession = acc
    rows = tle.csv_rows(42, "EXAMPLE", years, tle.leverage(years))
    assert set(rows[0]) == set(tle.CSV_FIELDS) and rows[0]["label"] == tle.LABEL
    ebitda = {r["fiscal_year_end"]: r["accession"] for r in rows if r["figure"] == "ebitda"}
    assert ebitda == {"2025-12-31": "A-25", "2024-12-31": "A-24", "2023-12-31": "A-23"}
    assert any(r["figure"] == "median_ratio" and r["accession"] == "A-25" for r in rows)


def test_the_command_over_the_universe_and_its_refusal(monkeypatch, tmp_path, capsys):
    class Candidate:
        cik = 42

    class Counted:
        position = 3
        candidate = Candidate()

    class Outcome:
        counted = (Counted(),)

    choice = tin.Choice(42, "EXAMPLE CORP", tmp_path / "x.zip", "0000000042-26-000001", None, None, None, "")

    def fake(args, measures, digest, approved, also=None, earlier=None):
        newest, *rest = three()
        earlier[42] = rest
        return Outcome(), [(3, choice, newest)]

    monkeypatch.setattr(cli, "_treasury_universe", fake)
    out = tmp_path / "lev.csv"
    assert cli.main(["treasury", "leverage", "--write", str(out)]) == 0
    text = capsys.readouterr().out
    assert "not a rating, a recommendation or a covenant" in text and "EXAMPLE CORP" in text
    rows = list(csv.DictReader(out.open()))
    assert next(r for r in rows if r["figure"] == "median_ratio")["available"] == "yes"
    monkeypatch.setattr(cli, "_treasury_universe", lambda *a, **k: (cli.EXIT_QA_FAILED, None))
    assert cli.main(["treasury", "leverage"]) == cli.EXIT_QA_FAILED


@pytest.mark.usefixtures("universe")
def test_the_real_universe_loop_reads_the_earlier_10ks(monkeypatch):
    from tests.test_treasury_inputs import TEN_KS

    loaded = []
    real = cli.xbrl_filing.load_zip
    monkeypatch.setattr(cli.xbrl_filing, "load_zip", lambda path, c, m: loaded.append(path) or real(path, c, m))
    earlier = {}
    args = argparse.Namespace(map=tin.MAP, as_of=date(2026, 11, 28), ranked=Path("r"), approvals=Path("a"),
                              raw=Path("data/raw/sec"), cache=Path("c"), manifest=Path("m"), defects=Path("d"),
                              reviews=Path("v"))  # fmt: skip
    _, results = cli._treasury_universe(args, tin.read_map(args.map), tin.APPROVED_MAP_SHA256, True, earlier=earlier)
    # all three 10-Ks are usable at the cutoff: the latest, then the two before, newest first
    assert len(results) == 1 and len(earlier[42]) == len(TEN_KS) - 1
    assert [p.name.split("__")[-1][:20] for p in loaded] == [k.accession for k in TEN_KS]


HSY = Path("data/raw/sec/2026-12-14-2/hsy") / (
    "Archives__edgar__data__47111__000162828026008586__0001628280-26-008586-xbrl.zip"
)


@pytest.mark.skipif(not HSY.exists(), reason="the raw SEC snapshot is not present")
def test_hershey_fy2025_reference(tmp_path):
    out = tmp_path / "hsy.csv"
    assert cli.main(["treasury", "leverage", "--zip", str(HSY), "--write", str(out)]) == 0
    by = {r["figure"]: r for r in csv.DictReader(out.open())}
    assert by["ebitda"]["value"] == "1945229000"  # operating profit 1,441.5 + D&A 503.7
    assert by["current_debt"]["value"] == "721873000" and by["long_term_debt"]["value"] == "4681194000"
    assert by["net_debt"]["available"] == "no"  # only cash including restricted cash is presented
    assert by["median_ratio"]["available"] == "no" and "one year only" in by["median_ratio"]["why"]
