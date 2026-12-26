"""Slice 7b: `aegis export powerbi` over pinned logged results (D-170, Codex ZZZ1); synthetic run logs, plus the real
pinned entries when this Mac has them. Exposures are SIMULATED."""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from aegis import cli, runlog
from aegis.export import powerbi as pb
from aegis.portfolio.book import Pin
from aegis.portfolio.exposures import G4_NOTE
from tests.test_powerbi import exposure_rows, treasury_rows, watch_rows


def make_log(tmp_path: Path, *, as_of=date(2026, 11, 28), other_watch=False, edit_ranked=False, watch_ranked=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    ranked, rules = tmp_path / "ranked.csv", tmp_path / "rules.csv"
    ranked.write_text("position,tier,cik,name,sic_group\n1,primary,11,ALPHA CO,D manufacturing\n"
                      "2,primary,22,BETA CO,F-G trade\n3,primary,33,GAMMA CO,D manufacturing\n")  # fmt: skip
    shutil.copy(pb.RULES, rules)
    log = tmp_path / "run_log.jsonl"
    t = runlog.evidence("treasury table", 47111, date(2026, 11, 28), {"ranked": ranked}, {},
                        {"rows": treasury_rows(), "exit": 0}, log=log)  # fmt: skip
    w_ranked = ranked
    if watch_ranked is not None:
        w_ranked = tmp_path / "ranked_watch.csv"
        w_ranked.write_text(watch_ranked)
    inputs = {"ranked": w_ranked, "monitor rules": rules}
    w = runlog.evidence("monitor watchlist", 47111, date(2026, 11, 28), inputs, {},
                        {"rows": watch_rows(), "count": {"counted": []}, "exit": 2}, log=log)  # fmt: skip
    we = runlog.result_of(w, log)
    x = runlog.evidence("portfolio exposures", 47111, as_of, {}, {},
                        {"rows": exposure_rows(), "watchlist_entry": "f" * 64 if other_watch else we["entry_id"],
                         "watchlist_result_sha256": we["result_sha256"], "exit": 0}, log=log)  # fmt: skip
    if edit_ranked:
        ranked.write_text(ranked.read_text() + "\n")
    pins = {}
    for name, entry in (("treasury", t), ("watchlist", w), ("exposures", x)):
        e = runlog.result_of(entry, log)
        pins[name] = Pin(e["entry_id"], e["result_sha256"], e["as_of"], e["command"])
    return log, ranked, rules, pins


def test_the_pins_name_the_logged_results():
    p = pb.pinned_sources()
    assert p["treasury"].entry_id.startswith("367792fa4043") and p["treasury"].command == "treasury table"
    assert p["watchlist"].entry_id.startswith("3f534829f9ef")
    assert p["exposures"].entry_id.startswith("af6e1196fb30") and p["exposures"].command == "portfolio exposures"
    assert {pin.as_of for pin in p.values()} == {"2026-11-28"}


def test_the_sources_are_read_and_cross_checked(tmp_path):
    log, ranked, rules, pins = make_log(tmp_path)
    t, w, x, ranked_rows, rule_rows, sources = pb.read_sources(log, ranked, rules, pins)
    assert len(t["rows"]) == 18 and len(ranked_rows) == 3 and len(rule_rows) == 7
    assert sources["watchlist"]["entry_id"] == pins["watchlist"].entry_id and sources["ranked"]["sha256"]
    assert pb.problems(pb.build(t, w, x, ranked_rows, rule_rows)) == []


def test_a_different_pin_is_refused(tmp_path):
    log, ranked, rules, pins = make_log(tmp_path)
    pins["treasury"] = Pin(pins["treasury"].entry_id, "0" * 64, "2026-11-28", "treasury table")
    with pytest.raises(ValueError, match=r"treasury entry .* is not the approved one"):
        pb.read_sources(log, ranked, rules, pins)


@pytest.mark.parametrize("name", ["treasury", "watchlist", "exposures"])
def test_every_source_must_be_an_evidence_line(tmp_path, name):
    log, ranked, rules, pins = make_log(tmp_path)
    lines = [json.loads(x) for x in log.read_text().splitlines()]
    for e in lines:
        if e["entry_id"] == pins[name].entry_id:
            e |= {"event": "finished", "outcome": "shown"}
    log.write_text("".join(json.dumps(e) + "\n" for e in lines))
    with pytest.raises(ValueError, match="is not an evidence line"):
        pb.read_sources(log, ranked, rules, pins)


def test_different_as_of_dates_are_refused(tmp_path):
    log, ranked, rules, pins = make_log(tmp_path, as_of=date(2026, 11, 27))
    with pytest.raises(ValueError, match="different as-of dates"):
        pb.read_sources(log, ranked, rules, pins)


def test_exposures_from_another_watchlist_are_refused(tmp_path):
    log, ranked, rules, pins = make_log(tmp_path, other_watch=True)
    with pytest.raises(ValueError, match="not built from the pinned watchlist"):
        pb.read_sources(log, ranked, rules, pins)


def test_an_edited_metadata_file_is_refused(tmp_path):
    log, ranked, rules, pins = make_log(tmp_path, edit_ranked=True)
    with pytest.raises(ValueError, match=r"ranked list .* is not the file the pinned entries read"):
        pb.read_sources(log, ranked, rules, pins)
    log, ranked, rules, pins = make_log(tmp_path / "b")
    rules.write_text(rules.read_text() + "\n")
    with pytest.raises(ValueError, match="rules file"):
        pb.read_sources(log, ranked, rules, pins)


def test_the_command_writes_once_and_logs(tmp_path, monkeypatch, capsys):
    log, ranked, rules, pins = make_log(tmp_path / "a")
    monkeypatch.setattr(pb, "pinned_sources", lambda: pins)
    out, ev = tmp_path / "powerbi", tmp_path / "ev.jsonl"
    argv = ["export", "powerbi", "--out", str(out), "--watchlist-log", str(log), "--ranked", str(ranked),
            "--rules", str(rules), "--log", str(ev)]  # fmt: skip
    assert cli.main(argv) == 0
    printed = capsys.readouterr().out
    assert printed.startswith(pb.SIMULATED) and G4_NOTE in printed and "DAX unverified" in printed
    (e,) = runlog.read_log(ev)
    r = e["result"]
    import hashlib

    assert e["command"] == "export powerbi" and e["as_of"] == "2026-11-28" and r["dax_verified"] is False
    assert r["manifest_sha256"] == hashlib.sha256((out / "manifest.json").read_bytes()).hexdigest()
    assert r["sources"]["exposures"]["entry_id"] == pins["exposures"].entry_id
    saved = json.loads((out / "manifest.json").read_text())
    assert r["files"] == saved["files"] and saved["sources"] == json.loads(json.dumps(r["sources"]))
    assert cli.main(argv[:-2]) == cli.EXIT_NOT_FOUND  # the folder exists: never overwritten
    assert "never overwrites" in capsys.readouterr().err


def test_the_committed_dictionary_is_the_generated_one():
    assert pb.DICTIONARY.read_text() == pb.dictionary()


REAL = Path("outputs/run_log.jsonl")


@pytest.mark.skipif(not REAL.exists(), reason="the run log is local data")
def test_the_real_pinned_sources_read_and_build(tmp_path):
    t, w, x, ranked, rules, sources = pb.read_sources(REAL)
    tables = pb.build(t, w, x, ranked, rules)
    assert pb.problems(tables) == [] and len(tables["fact_treasury"]) == 1871
    assert sources["exposures"]["commit"].startswith("aab4153")


def test_a_ranked_list_the_watchlist_did_not_read_is_refused(tmp_path):
    log, ranked, rules, pins = make_log(tmp_path, watch_ranked="position,tier,cik,name,sic_group\n")
    with pytest.raises(ValueError, match="ranked list"):
        pb.read_sources(log, ranked, rules, pins)
