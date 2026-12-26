"""Slice 5c: `aegis monitor watchlist` over a faked gate (D-158); synthetic data only."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from aegis import cli, runlog
from aegis.monitor import engine as me
from aegis.monitor import rules as mr
from aegis.treasury import inputs as tin
from aegis.treasury import table as ttb
from aegis.universe import admit
from tests.test_monitor_engine import pair
from tests.test_treasury_funding import val

GROUPS = ["A", "B", "C", "D"]


def judged(pos, cik, tier="primary"):
    place = {
        "position": str(pos),
        "tier": tier,
        "cik": str(cik),
        "name": f"ISSUER  {cik}",
        "sic_group": GROUPS[pos % 4],
    }
    years = [SimpleNamespace(zip=Path(f"{cik}-{y}.zip")) for y in ("26", "25", "24")]
    return admit.Judged(place, SimpleNamespace(status="pass", years=years))


def world(monkeypatch, tmp_path, n=21, no_prior=(), unassessable=(), on=(), status="met"):
    """n admitted issuers (CIK 9001..), each with a consistent latest/prior pair; `unassessable` issuers lose both
    anchors' inputs, `on` issuers have negative EBITDA (S2 fires)."""
    js = [judged(i + 1, 9001 + i, "primary" if i < 30 else "reserve 1") for i in range(n)]
    outcome = admit.Outcome(js, [j.ranked() for j in js][:20], status, "")
    monkeypatch.setattr(cli.universe_filings, "require_approved", lambda *a: "x")
    monkeypatch.setattr(cli.universe_filings, "read_ranked", lambda *a: [])
    monkeypatch.setattr(cli.universe_filings, "issuer_ten_ks", lambda cik, raw: [])
    monkeypatch.setattr(cli.xbrl_taxonomy, "verify", lambda *a: [])
    seen = {}

    def judge(*a, through=None, **k):
        seen["through"] = through
        return outcome

    monkeypatch.setattr(admit, "judge", judge)

    def choose_pair(cik, name, zips, ten_ks, as_of):
        for y in ("26", "25"):
            (tmp_path / f"{cik}-{y}.zip").write_bytes(f"zip {cik} {y}".encode())
        latest = tin.Choice(cik, name, zip=tmp_path / f"{cik}-26.zip", accession=f"{cik:010d}-26-000001")
        prior = None if cik in no_prior else tin.Choice(cik, name, zip=tmp_path / f"{cik}-25.zip",
                                                        accession=f"{cik:010d}-25-000001")  # fmt: skip
        return latest, prior

    monkeypatch.setattr(me, "choose_pair", choose_pair)
    monkeypatch.setattr(cli.xbrl_filing, "load_zip", lambda z, *a: z)

    def extract(filing, measures, cik, accession, map_digest, issuer_rows=()):
        newest, older = pair()
        got = older if "-25-" in accession or "-25-" in str(filing) or "000014" in str(filing) else newest
        if cik in unassessable:
            got.values = [v for v in got.values if v.measure not in ("operating_income", "dividends")]
        if cik in on and got is newest:
            got.values = [v for v in got.values if not (v.measure == "operating_income" and v.offset == 0)]
            got.values.append(val("operating_income", -500))
        got.accession = accession
        return got

    monkeypatch.setattr(tin, "extract", extract)
    ok = [ttb.Compared("x", None, None, True, "", "x")]
    monkeypatch.setattr(cli, "_hershey_check", lambda args: (ok, 2025, {}))
    s7 = {"checks": [{"year": "latest", "fiscal_year": 2025, "monitor": "1", "m1": 1.0, "equal": True}],
          "by_hand": "cleared", "engine": "cleared"}  # fmt: skip
    monkeypatch.setattr(cli, "_hershey_s7", lambda args, s: s7)
    for name in ("HSY_REFERENCE_ZIP", "HSY_PRIOR_ZIP"):  # the evidence hashes both files; the real ones are local data
        stand_in = tmp_path / "hsy" / getattr(cli, name).name
        stand_in.parent.mkdir(exist_ok=True)
        stand_in.write_bytes(name.encode())
        monkeypatch.setattr(cli, name, stand_in)
    return outcome, seen


def run(tmp_path, *extra):
    out, log = tmp_path / "w.csv", tmp_path / "log.jsonl"
    code = cli.main(["monitor", "watchlist", "--write", str(out), "--log", str(log), *extra])
    rows = list(csv.DictReader(out.open())) if out.exists() else []
    entries = runlog.read_log(log) if log.exists() else []
    return code, rows, entries


def test_the_run_assesses_every_admitted_issuer_ranks_and_logs(monkeypatch, tmp_path, capsys):
    world(monkeypatch, tmp_path, on=(9005,))
    code, rows, (entry,) = run(tmp_path)
    text = capsys.readouterr().out
    assert code == 0 and "21 admitted issuers" in text and "not a rating, a forecast or advice" in text
    assert "Hershey (reference)" in text and "count applied again: 21 count" in text
    issuers = [r for r in rows if r["reference"] == "no"]
    assert len({r["cik"] for r in issuers}) == 21 and len(issuers) == 21 * len(mr.read_rules())
    assert issuers[0]["cik"] == "9005" and issuers[0]["watch"] == me.ON  # the watchlist comes first
    assert {r["counted"] for r in issuers if r["cik"] == "9021"} == {"no"}  # admitted, not counted, still assessed
    hsy = [r for r in rows if r["reference"] == "yes"]
    assert {r["cik"] for r in hsy} == {"47111"} and hsy[0]["counted"] == "no"
    assert entry["command"] == "monitor watchlist" and entry["result"]["exit"] == 0
    res = entry["result"]
    assert res["policy_sha256"] == mr.APPROVED_POLICY_SHA256 and res["rules_sha256"] == mr.APPROVED_RULES_SHA256
    assert res["map_sha256"] == tin.APPROVED_MAP_SHA256 and res["count"]["status"] == "met"
    assert res["rows"] == json.loads(json.dumps(rows))
    assert len(res["filings"]) == 21 * 2 + 2 and "monitor rules" in entry["inputs"]


def test_s3_rows_are_bounds_and_never_cleared(monkeypatch, tmp_path):
    world(monkeypatch, tmp_path)
    _, rows, _ = run(tmp_path)
    s3 = [r for r in rows if r["signal"] == "S3"]
    assert s3 and all("rates:cover_+300bp@latest" in r["bound"] and r["state"] != mr.CLEARED for r in s3)
    assert all(r["bound"] == "" for r in rows if r["signal"] == "S2")


def test_an_issuer_without_a_prior_10k_has_its_changes_unavailable(monkeypatch, tmp_path):
    world(monkeypatch, tmp_path, no_prior=(9003,))
    _, rows, _ = run(tmp_path)
    mine = {r["signal"]: r for r in rows if r["cik"] == "9003"}
    assert mine["S1"]["state"] == mr.UNAVAILABLE and mine["S1"]["prior_accession"] == ""
    assert "(prior)" in mine["S1"]["why"] and mine["S2"]["state"] == mr.CLEARED


def test_not_assessed_issuers_leave_the_count_and_name_the_next_reserve(monkeypatch, tmp_path, capsys):
    world(monkeypatch, tmp_path, unassessable=(9001, 9002))
    code, rows, (entry,) = run(tmp_path)
    text = capsys.readouterr().out
    assert code == cli.EXIT_QA_FAILED and "release reserve 1" in text and "Guohuan's call" in text
    assert entry["result"]["not_assessed"] == [9001, 9002] and entry["result"]["count"]["next_tier"] == "reserve 1"
    assert {r["watch"] for r in rows if r["cik"] in ("9001", "9002")} == {me.NOT_ASSESSED}
    assert rows[-len(mr.read_rules()) - 1]["watch"] == me.NOT_ASSESSED  # last before Hershey
    assert len(rows) == 22 * len(mr.read_rules())  # the CSV and the evidence line are still written


def test_through_is_passed_to_the_gate_and_a_stopped_gate_refuses(monkeypatch, tmp_path, capsys):
    _, seen = world(monkeypatch, tmp_path)
    run(tmp_path, "--through", "reserve 4")
    assert seen["through"] == "reserve 4"
    stopped = tmp_path / "stopped"
    stopped.mkdir()
    world(monkeypatch, stopped, status="download")
    code, rows, entries = run(stopped)
    assert code == cli.EXIT_QA_FAILED and rows == [] and entries == []
    assert "gate stopped before the monitor could run" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["rules", "policy", "map"])
def test_unapproved_rules_policy_or_map_are_refused(monkeypatch, tmp_path, capsys, bad):
    world(monkeypatch, tmp_path)
    extra = []
    if bad == "rules":
        f = tmp_path / "rules.csv"
        f.write_text(mr.RULES.read_text().replace("0.5", "0.6", 1))
        extra = ["--rules", str(f)]
    elif bad == "policy":
        monkeypatch.setattr(mr, "WATCH_MIN_DIMENSIONS", 3)
    else:
        f = tmp_path / "map.csv"
        f.write_text(tin.MAP.read_text() + "\n")
        extra = ["--map", str(f)]
    code, rows, entries = run(tmp_path, *extra)
    assert code in (cli.EXIT_QA_FAILED, cli.EXIT_NOT_FOUND) and rows == [] and entries == []
    assert "refused" in capsys.readouterr().err


def test_an_as_of_after_the_cutoff_is_refused(monkeypatch, tmp_path):
    world(monkeypatch, tmp_path)
    assert run(tmp_path, "--as-of", "2026-12-01")[0] == cli.EXIT_NOT_FOUND


def test_the_order_key():
    a = me.assess(mr.read_rules(), me.Snapshot())
    assert me.order_key(3, None) == (3, 0, 3) and me.watch_of(None) == me.NOT_ASSESSED
    assert me.order_key(1, a)[0] == me.WATCH_ORDER[a.watch]


def test_a_hershey_failure_fails_the_run_and_earlier_dates_are_labelled(monkeypatch, tmp_path, capsys):
    world(monkeypatch, tmp_path)
    code, _, (entry,) = run(tmp_path, "--as-of", "2026-06-30")
    assert code == 0 and "fixed-universe historical diagnostic" in capsys.readouterr().out
    assert entry["result"]["hershey_s7"]["engine"] == "cleared" and "hershey_check" in entry["result"]
    bad = tmp_path / "bad"
    bad.mkdir()
    world(monkeypatch, bad)
    monkeypatch.setattr(cli, "_hershey_check", lambda args: ([ttb.Compared("x", None, None, False, "", "x")], 2025, {}))
    assert run(bad)[0] == cli.EXIT_QA_FAILED
    worse = tmp_path / "worse"
    worse.mkdir()
    world(monkeypatch, worse)
    s7 = {"checks": [], "by_hand": "fired", "engine": "cleared"}
    monkeypatch.setattr(cli, "_hershey_s7", lambda args, s: s7)
    assert run(worse)[0] == cli.EXIT_QA_FAILED


class FakeHistory:
    def __init__(self, values):
        self.values = values

    def value(self, line, year, default=None):
        return self.values.get((line, year), default)


@pytest.mark.parametrize(("m1_prior", "equal"), [(None, False), ("exact", True), ("off", False)])
def test_hershey_s7_checks_both_years_against_m1_and_by_hand(monkeypatch, tmp_path, m1_prior, equal):
    newest, older = pair()
    s = me.snapshot(newest, older)
    latest, prior = s.values[("fx", "revenue", "latest")], s.values[("fx", "revenue", "prior")]
    if not (latest.available and prior.available):  # the fixture's revenue: put a usable one in both
        s.values[("fx", "revenue", "latest")] = me.tfu.Figure("revenue", latest.value or 950, source="t")
        s.values[("fx", "revenue", "prior")] = me.tfu.Figure("revenue", prior.value or 1000, source="t")
    lv, pv = s.values[("fx", "revenue", "latest")].value, s.values[("fx", "revenue", "prior")].value
    hist = {("revenue", 2025): float(lv) / 1e6}
    if m1_prior == "exact":
        hist[("revenue", 2024)] = float(pv) / 1e6
    elif m1_prior == "off":
        hist[("revenue", 2024)] = float(pv) / 1e6 + 0.001  # $1,000 off
    monkeypatch.setattr(cli.model_history, "load_history", lambda con, cik, as_of: FakeHistory(hist))
    db = tmp_path / "m1.duckdb"
    cli.duckdb.connect(str(db)).close()
    args = SimpleNamespace(db=db, history_as_of=None, rules=mr.RULES)
    got = cli._hershey_s7(args, s)
    assert [c["fiscal_year"] for c in got["checks"]] == [2025, 2024]
    assert got["checks"][0]["equal"] and got["checks"][1]["equal"] is equal
    assert got["by_hand"] == got["engine"] != mr.UNAVAILABLE
    assert (
        cli._hershey_s7(SimpleNamespace(db=tmp_path / "none", history_as_of=None, rules=mr.RULES), s)
        == cli.EXIT_NOT_FOUND
    )


@pytest.mark.parametrize(("latest", "expected"), [("905", "cleared"), ("900", "fired"), ("899", "fired")])
def test_hershey_s7_by_hand_divides_by_the_prior_year(monkeypatch, tmp_path, latest, expected):
    newest, older = pair()
    s = me.snapshot(newest, older)
    s.values[("fx", "revenue", "latest")] = me.tfu.Figure("revenue", me.Decimal(latest), source="t")
    s.values[("fx", "revenue", "prior")] = me.tfu.Figure("revenue", me.Decimal("1000"), source="t")
    hist = {("revenue", 2025): float(latest) / 1e6, ("revenue", 2024): 0.001}
    monkeypatch.setattr(cli.model_history, "load_history", lambda con, cik, as_of: FakeHistory(hist))
    db = tmp_path / "m1.duckdb"
    cli.duckdb.connect(str(db)).close()
    got = cli._hershey_s7(SimpleNamespace(db=db, history_as_of=None, rules=mr.RULES), s)
    assert got["by_hand"] == got["engine"] == expected and all(c["equal"] for c in got["checks"])
