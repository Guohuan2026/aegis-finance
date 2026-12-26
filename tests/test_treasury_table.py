"""Slice 4f: the universe treasury table, its evidence line and the Hershey cross-check against M3 (D-154)."""

from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from aegis import cli, runlog
from aegis.credit import metrics as credit_metrics
from aegis.treasury import funding as tfu
from aegis.treasury import fx as tfx
from aegis.treasury import inputs as tin
from aegis.treasury import leverage as tle
from aegis.treasury import rates as tra
from aegis.treasury import table as ttb
from aegis.xbrl.filing import Fact
from tests.test_treasury_funding import END, M, extract, val
from tests.test_treasury_fx import filing, geo_fact
from tests.test_treasury_inputs import universe  # noqa: F401 (the faked gate fixture)
from tests.test_treasury_leverage import three


def rows_of(got=None, earlier=None, geo=None):
    got = got or extract()
    geo = geo or (geo_fact(tfx.US, 2650),)
    return ttb.issuer_rows(42, "EXAMPLE CORP", got, filing(*geo), earlier or [])


def test_the_table_is_the_four_slice_csvs_unchanged():
    got = extract()
    f = filing(geo_fact(tfx.US, 2650))
    rows = ttb.issuer_rows(42, "EXAMPLE CORP", got, f, [])
    expected = {
        "funding": tfu.csv_rows(42, "EXAMPLE CORP", got, tfu.funding(got)),
        "rates": tra.csv_rows(42, "EXAMPLE CORP", got, tra.rates(got), tra.percentages(f, got)),
        "fx": tfx.csv_rows(42, "EXAMPLE CORP", got, tfx.fx(got, tfx.geography(f, got))),
        "leverage": tle.csv_rows(42, "EXAMPLE CORP", [got], tle.leverage([got])),
    }
    added = ("tool", "unit", "value_unrounded")
    for tool in ttb.TOOLS:
        mine = [{k: v for k, v in r.items() if k not in added} for r in rows if r["tool"] == tool]
        theirs = [{k: r.get(k, "") for k in ttb.CSV_FIELDS if k not in added} for r in expected[tool]]
        assert mine == theirs and mine
        assert all(set(r) <= set(ttb.CSV_FIELDS) for r in expected[tool])  # no field dropped
    for r in rows:
        if r["value"]:
            places = len(r["value"].split(".")[1]) if "." in r["value"] else 0
            assert str(round(Decimal(r["value_unrounded"]), places)) == r["value"]
        else:
            assert r["value_unrounded"] == ""
    assert {r["unit"] for r in rows} >= {"USD", "days", "x", "fraction"}
    assert [r["tool"] for r in rows] == sorted((r["tool"] for r in rows), key=ttb.TOOLS.index)


def test_headline_takes_each_figure_once_and_the_latest_10ks_summary():
    newest, *rest = three()
    h = ttb.headline(rows_of(newest, rest))
    assert set(h) == {(t, f) for t, f, _, _ in ttb.HEADLINE}
    assert h[("fx", "foreign_share")]["available"] == "yes" and h[("funding", "ccc")]["tool"] == "funding"
    assert h[("leverage", "median_ratio")]["available"] == "yes"
    assert h[("leverage", "median_ratio")]["accession"] == newest.accession


def test_a_missing_figure_is_absent_from_the_headline_not_invented():
    h = ttb.headline([r for r in rows_of() if r["figure"] != "ccc"])
    assert ("funding", "ccc") not in h


class FakeOutcome:
    class Counted:
        position = 3

        class candidate:
            cik = 42

    counted = (Counted(),)


def fake_universe(tmp_path, earlier_years=True):
    zips = [tmp_path / f"z{i}.zip" for i in range(3)]
    for z in zips:
        z.write_bytes(z.name.encode())
    choices = [
        tin.Choice(42, "EXAMPLE CORP", z, f"0000000042-2{6 - i}-000001", None, None, None, "")
        for i, z in enumerate(zips)
    ]
    choice = choices[0]

    def fake(args, measures, digest, approved, also=None, earlier=None, read=None):
        newest, *rest = three()
        also(42, filing(geo_fact(tfx.US, 2650)), newest)
        earlier[42] = rest if earlier_years else []
        read += choices
        return FakeOutcome(), [(3, choice, newest)]

    return fake


def test_the_command_shows_writes_and_logs(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli, "_treasury_universe", fake_universe(tmp_path))
    out, log = tmp_path / "table.csv", tmp_path / "log.jsonl"
    assert cli.main(["treasury", "table", "--write", str(out), "--log", str(log)]) == 0
    text = capsys.readouterr().out
    assert "EXAMPLE CORP" in text and "no new arithmetic" in text and "not a rating or advice" in text
    rows = list(csv.DictReader(out.open()))
    assert {r["tool"] for r in rows} == set(ttb.TOOLS)
    (entry,) = runlog.read_log(log)
    assert entry["command"] == "treasury table" and entry["result"]["exit"] == 0
    assert [k for k in entry["inputs"] if k.startswith("zip ")] == ["zip 01 z0.zip", "zip 02 z1.zip", "zip 03 z2.zip"]
    assert entry["inputs"]["map"]["sha256"] == tin.map_sha256(tin.MAP)
    assert entry["result"]["rows"] == json.loads(json.dumps(rows))  # the recorded figures are the CSV's
    assert [f["accession"] for f in entry["result"]["filings"]] == [
        "0000000042-26-000001",
        "0000000042-25-000001",
        "0000000042-24-000001",
    ]
    assert "qa member_sum_pairs" in entry["inputs"] and "hershey_check" not in entry["result"]
    assert runlog.result_of(entry["entry_id"], log)["result_sha256"] == entry["result_sha256"]


def test_without_log_nothing_is_recorded_and_refusals_pass_through(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "_treasury_universe", fake_universe(tmp_path))
    assert cli.main(["treasury", "table"]) == 0
    assert not (tmp_path / "log.jsonl").exists()
    monkeypatch.setattr(cli, "_treasury_universe", lambda *a, **k: (cli.EXIT_QA_FAILED, None))
    assert cli.main(["treasury", "table", "--log", str(tmp_path / "log.jsonl")]) == cli.EXIT_QA_FAILED


def test_a_log_that_cannot_be_written_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "_treasury_universe", fake_universe(tmp_path))
    blocked = tmp_path / "dir"
    blocked.mkdir()
    assert cli.main(["treasury", "table", "--log", str(blocked)]) == cli.EXIT_QA_FAILED


@pytest.mark.usefixtures("universe")
def test_the_real_loop_lists_every_zip_it_reads():
    read, earlier = [], {}
    args = argparse.Namespace(map=tin.MAP, as_of=date(2026, 11, 28), ranked=Path("r"), approvals=Path("a"),
                              raw=Path("data/raw/sec"), cache=Path("c"), manifest=Path("m"), defects=Path("d"),
                              reviews=Path("v"))  # fmt: skip
    _, results = cli._treasury_universe(args, tin.read_map(args.map), tin.APPROVED_MAP_SHA256, True, earlier=earlier,
                                        read=read)  # fmt: skip
    assert len(read) == len(results) + len(earlier[42]) == 3 and len({c.zip for c in read}) == 3
    assert [c.accession for c in read] == [results[0][1].accession, *(g.accession for g in earlier[42])]


# the cross-check

ACC = "0000000042-26-000001"
SAME = {"IS": ACC, "BS": ACC, "CF": ACC}


def m3_like(got, **override):
    """M3 lines that agree with every single-line check of `got`, in $ millions with M3's signs, and the components
    credit.metrics derives from them."""
    lines = {}
    for c in ttb.CHECKS:
        if len(c.treasury) == 1 and c.m3[0][0] == "line":
            v = got.get(c.treasury[0][0])
            lines[c.m3[0][1]] = None if v is None or v.value is None else float(v.value / M) * c.m3[0][2]
    lines |= override
    need = (
        "operating_income",
        "d_and_a",
        "short_term_debt",
        "current_ltd",
        "long_term_debt",
        "cash",
        "interest_net",
        "cfo",
        "capex",
    )
    parts = credit_metrics.components(*(lines[n] for n in need)) if all(lines.get(n) is not None for n in need) else {}
    return lines.get, parts.get


def checked_extract():
    got = extract(
        val("cash_including_restricted", 170, "reported"),
        val("interest_expense_net", -12, "reported"),
        val("revenue", 3650),
        val("operating_income", 300),
        val("depreciation_and_amortization", 40),
        val("current_long_term_debt_and_leases", 69),
        val("long_term_debt_and_leases_noncurrent", 400),
        val("dividends_common", 40),
    )
    got.accession = ACC
    return got


def by(found, name):
    return next(c for c in found if c.name == name)


def test_every_equation_holds_with_its_named_scope():
    got = checked_extract()
    found = ttb.cross_check(got, *m3_like(got), SAME)
    assert [c.name for c in found] == [c.name for c in ttb.CHECKS] and all(c.passed for c in found)
    assert len(found) == 16 and "restricted" in by(found, "cash_including_restricted").note
    assert by(found, "capex").m3 == by(found, "capex").treasury  # M3's negative outflow, turned
    assert by(found, "net_debt_restricted_inclusive").treasury == (30 + 69 + 400 - 170) * M
    assert by(found, "ebitda").equation == "operating_income + depreciation_and_amortization = M3 component ebitda"


def test_a_residual_beyond_rounding_fails_and_rounding_does_not():
    got = checked_extract()
    off = ttb.cross_check(got, *m3_like(got, cfo=150.002), SAME)
    assert {c.name for c in off if not c.passed} == {"cfo", "fcf"}
    assert "residual" in by(off, "cfo").note
    near = ttb.cross_check(got, *m3_like(got, cfo=150.0004), SAME)
    assert all(c.passed for c in near)


def test_a_wrong_sign_or_missing_value_fails():
    got = checked_extract()
    assert not by(ttb.cross_check(got, *m3_like(got, capex=200.0), SAME), "capex").passed
    gone = ttb.cross_check(got, *m3_like(got, cash=None), SAME)
    assert not by(gone, "cash_including_restricted").passed and not by(gone, "net_debt_restricted_inclusive").passed
    absent = extract(val("operating_income", None, "absent"))
    absent.accession = ACC
    assert not by(ttb.cross_check(absent, *m3_like(got), SAME), "operating_income").passed


def test_m1_lines_from_another_filing_fail_every_equation():
    got = checked_extract()
    other = ttb.cross_check(got, *m3_like(got), SAME | {"BS": "0000000042-25-000001"})
    assert not any(c.passed for c in other) and "M1 BS from 0000000042-25-000001" in other[0].note
    missing = ttb.cross_check(got, *m3_like(got), {"IS": ACC, "BS": ACC})
    assert not any(c.passed for c in missing) and "no M1 CF accession" in missing[0].note


HSY = cli.HSY_REFERENCE_ZIP
DB = Path("data/local/aegis_m1.duckdb")


@pytest.mark.skipif(not (HSY.exists() and DB.exists()), reason="the raw SEC snapshot or M1's DuckDB is not present")
def test_hershey_fy2025_equals_m3(tmp_path, capsys):
    log = tmp_path / "log.jsonl"
    assert cli.main(["treasury", "check", "--log", str(log)]) == 0
    assert "16 of 16 equations hold" in capsys.readouterr().out
    (entry,) = runlog.read_log(log)
    assert entry["command"] == "treasury check" and entry["result"]["fiscal_year"] == 2025
    assert all(c["passed"] for c in entry["result"]["checks"])
    assert entry["inputs"]["hsy_zip"]["sha256"] and entry["inputs"]["db"]["sha256"]


def test_table_check_records_the_check_and_fails_on_any_failed_equation(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "_treasury_universe", fake_universe(tmp_path))
    db = tmp_path / "m1.duckdb"
    db.write_bytes(b"db")
    good = ttb.Compared("cfo", Decimal(1), Decimal(1), True, "", "cfo = M3 line cfo")
    bad = ttb.Compared("capex", Decimal(1), Decimal(2), False, "residual -1 beyond 0", "capex = - M3 line capex")
    for found, code in (([good], 0), ([good, bad], cli.EXIT_QA_FAILED)):
        log = tmp_path / f"log{code}.jsonl"
        monkeypatch.setattr(cli, "_hershey_check", lambda args, f=found: (f, 2025, {"db": db}))
        assert cli.main(["treasury", "table", "--check", "--log", str(log)]) == code
        (entry,) = runlog.read_log(log)
        assert entry["result"]["exit"] == code and entry["result"]["hershey_check"]["fiscal_year"] == 2025
        assert [c["passed"] for c in entry["result"]["hershey_check"]["checks"]] == [c.passed for c in found]
    log = tmp_path / "check.jsonl"
    assert cli.main(["treasury", "check", "--log", str(log)]) == cli.EXIT_QA_FAILED
    assert runlog.read_log(log)[0]["inputs"]["db"]["sha256"]
    monkeypatch.setattr(cli, "_hershey_check", lambda args: cli.EXIT_NOT_FOUND)
    assert cli.main(["treasury", "table", "--check"]) == cli.EXIT_NOT_FOUND


def test_units_follow_each_slices_naming():
    assert ttb.unit("funding", "ccc") == "days" and ttb.unit("funding", "need_after_dividends") == "USD"
    assert ttb.unit("rates", "cover_+300bp") == "x" and ttb.unit("rates", "info_X") == "percent as tagged"
    assert ttb.unit("fx", "revenue_change_share_-10pct") == "fraction" and ttb.unit("fx", "foreign_share") == "fraction"
    assert ttb.unit("leverage", "median_ratio") == "x" and ttb.unit("leverage", "target_+0.0x") == "x"
    assert ttb.unit("leverage", "comparability") == "years" and ttb.unit("leverage", "net_debt") == "USD"


def test_tagged_percentages_keep_their_exact_value():
    pct = Fact("us-gaap:ShortTermDebtPercentageBearingVariableInterestRate", Decimal("0.25"), 4, None, END,
               "xbrli:pure", (), entity="0000000042")  # fmt: skip
    rows = rows_of(geo=(geo_fact(tfx.US, 2650), pct))
    (info,) = [r for r in rows if r["figure"].startswith("info_")]
    assert info["value_unrounded"] == "0.25" and info["unit"] == "percent as tagged"


def test_a_value_with_an_unusable_status_never_enters_an_equation():
    got = checked_extract()
    got.values = [v for v in got.values if v.measure != "cfo"] + [val("cfo", 150, "unexpected_sign")]
    found = ttb.cross_check(got, *m3_like(checked_extract()), SAME)
    assert not by(found, "cfo").passed and "unexpected_sign" in by(found, "cfo").note


@pytest.mark.skipif(not (HSY.exists() and DB.exists()), reason="the raw SEC snapshot or M1's DuckDB is not present")
def test_hershey_fails_when_m1s_year_comes_from_another_filing(monkeypatch, capsys):
    from dataclasses import replace

    real = cli.model_history.load_history

    def moved(con, cik, as_of, *a):
        h = real(con, cik, as_of, *a)
        return replace(h, accession={**h.accession, ("BS", 2025): "0000000000-00-000000"})

    monkeypatch.setattr(cli.model_history, "load_history", moved)
    assert cli.main(["treasury", "check"]) == cli.EXIT_QA_FAILED
    assert "M1 BS from 0000000000-00-000000" in capsys.readouterr().out
