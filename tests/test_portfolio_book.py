"""Slice 6b: the simulated book joined to the pinned watchlist (D-165, Codex YYY4); synthetic run logs, plus the real
pinned entry when this Mac has it. SIMULATED amounts."""

from __future__ import annotations

import csv
import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from aegis import cli, runlog
from aegis.monitor.rules import SIGNALS
from aegis.portfolio import book as pb
from aegis.portfolio import exposures as x

ISSUERS = [(41, "1124198", "FLUOR CORP", "on"), (1, "1018724", "AMAZON COM INC", "indeterminate"),
           (8, "104169", "WALMART INC.", "indeterminate"), (2, "320193", "APPLE INC", "off"),
           (3, "1652044", "ALPHABET INC.", "not assessed"), (17, "93410", "CHEVRON CORP", "not assessed")]  # fmt: skip


def signal_rows(position, cik, name, watch, *, reference="no", signals=SIGNALS, **over):
    return [{"position": str(position), "cik": cik, "name": name, "tier": "primary", "counted": "yes",
             "reference": reference, "watch": watch, "watch_why": f"why {watch}", "signal": s, "state": "cleared"}
            | over for s in signals]  # fmt: skip


def result(issuers=ISSUERS, extra=()) -> dict:
    rows = [r for i in issuers for r in signal_rows(*i)]
    rows += signal_rows("", "47111", "Hershey", "indeterminate", reference="yes", counted="no")
    return {"rows": rows + list(extra), "exit": 2}


def logged(tmp_path: Path, res: dict, *, command="monitor watchlist", as_of=date(2026, 11, 28)) -> tuple[Path, pb.Pin]:
    log = tmp_path / "run_log.jsonl"
    entry = runlog.evidence(command, 47111, as_of, {}, {}, res, log=log)
    e = runlog.result_of(entry, log)
    return log, pb.Pin(e["entry_id"], e["result_sha256"], e["as_of"], e["command"])


@pytest.fixture(scope="module")
def config() -> x.Config:
    return x.read_config()


# the pinned entry


def test_the_pin_is_the_logged_watchlist_of_d163():
    p = pb.APPROVED_WATCHLIST
    assert p.entry_id.startswith("3f534829f9ef") and p.result_sha256.startswith("2a651da9f22d")
    assert (p.as_of, p.command) == ("2026-11-28", "monitor watchlist")


def test_the_pinned_entry_is_read_back(tmp_path):
    log, pin = logged(tmp_path, result())
    assert pb.pinned_watchlist(log, pin)["entry_id"] == pin.entry_id


@pytest.mark.parametrize("field", ["result_sha256", "as_of", "command"])
def test_any_other_property_is_refused(tmp_path, field):
    log, pin = logged(tmp_path, result())
    wrong = pb.Pin(**{**pin.__dict__, field: "x"})
    with pytest.raises(ValueError, match="not the approved watchlist"):
        pb.pinned_watchlist(log, wrong)


def test_a_tampered_result_is_refused(tmp_path):
    log, pin = logged(tmp_path, result())
    line = json.loads(log.read_text())
    line["result"]["rows"][0]["watch"] = "off"
    log.write_text(json.dumps(line) + "\n")
    with pytest.raises(ValueError, match="no longer matches its hash"):
        pb.pinned_watchlist(log, pin)


def test_a_pinned_entry_must_be_an_evidence_line(tmp_path):
    log, pin = logged(tmp_path, result())
    line = json.loads(log.read_text()) | {"event": "finished", "outcome": "shown"}
    log.write_text(json.dumps(line) + "\n")
    with pytest.raises(ValueError, match="is not an evidence line"):
        pb.pinned_watchlist(log, pin)


def test_a_missing_entry_is_refused(tmp_path):
    log, _ = logged(tmp_path, result())
    with pytest.raises(ValueError, match="no recorded result"):
        pb.pinned_watchlist(log, pb.Pin("f" * 64, "0", "2026-11-28", "monitor watchlist"))


# one watch state per issuer


def test_seven_signal_rows_collapse_to_one_state_and_hershey_is_left_out():
    states = pb.watch_states(result())
    assert set(states) == {int(i[1]) for i in ISSUERS} and 47111 not in states
    assert states[1124198] == pb.Issuer(1124198, "FLUOR CORP", "41", "primary", "yes", "on", "why on")


@pytest.mark.parametrize("field", ["watch", "watch_why", "name", "position", "tier", "counted"])
def test_disagreeing_rows_are_refused(field):
    rows = signal_rows(*ISSUERS[0])
    rows[3] = rows[3] | {field: "other"}
    with pytest.raises(ValueError, match=f"disagree on {field}"):
        pb.watch_states({"rows": rows})


@pytest.mark.parametrize("signals", [SIGNALS[:-1], (*SIGNALS, "S1"), (*SIGNALS[:-1], "S8")])
def test_a_missing_repeated_or_unknown_signal_is_refused(signals):
    with pytest.raises(ValueError, match="are not exactly"):
        pb.watch_states({"rows": signal_rows(*ISSUERS[0], signals=signals)})


def test_an_unknown_state_or_no_issuer_is_refused():
    with pytest.raises(ValueError, match="unknown watch state"):
        pb.watch_states({"rows": signal_rows(1, "42", "X", "maybe")})
    with pytest.raises(ValueError, match="no admitted issuer"):
        pb.watch_states({"rows": signal_rows("", "47111", "Hershey", "on", reference="yes")})


# the join and the totals


def test_the_join_is_many_to_one(config):
    states = pb.watch_states(result())
    book = x.generate(config, states)
    rows = pb.join(config, states, book)
    assert len(rows) == len(book) and len(rows) < 7 * len(states)  # never one row per signal
    assert [r["facility_id"] for r in rows] == [e.facility_id for e in book]
    for r in rows:
        assert r["watch"] == states[int(r["cik"])].watch and r["name"] == states[int(r["cik"])].name
        assert r["simulated"] == "true" and r["g4_note"] == x.G4_NOTE and list(r) == pb.DETAIL_FIELDS


def test_the_join_refuses_unmatched_issuers(config):
    states = pb.watch_states(result())
    book = x.generate(config, states)
    with pytest.raises(ValueError, match="issuers without exposure"):
        pb.join(config, states, [e for e in book if e.cik != 1124198])
    with pytest.raises(ValueError, match="exposures without a watch state"):
        pb.join(config, states, book + x.book(config, 42))


def test_totals_by_watch_state_reconcile(config):
    states = pb.watch_states(result())
    book = x.generate(config, states)
    got = {r["watch"]: r for r in pb.totals(config, states, book)}
    assert list(got) == [*pb.WATCHES, "all"]
    assert [got[w]["issuers"] for w in pb.WATCHES] == [1, 2, 1, 2] and got["all"]["issuers"] == 6
    for w in pb.WATCHES:
        mine = [e for e in book if states[e.cik].watch == w]
        assert Decimal(got[w]["funded"]) == sum(e.funded for e in mine)
        assert got[w]["facilities"] == len(mine)
    a = got["all"]
    assert Decimal(a["funded"]) + Decimal(a["undrawn"]) == Decimal(a["commitment"])
    assert all(r["simulated"] == "true" and r["basis"] == config.basis for r in got.values())


def test_totals_by_who_counts_reconcile(config):
    states = pb.watch_states(result())
    book = x.generate(config, states)
    got = {r["count"]: r for r in pb.totals(config, states, book, x.G4_NOTES["v2"], {1124198, 1018724})}
    assert list(got) == [*pb.COUNTS, "all"] and [r["issuers"] for r in got.values()] == [2, 4, 6]
    mine = [e for e in book if e.cik in (1124198, 1018724)]
    assert (Decimal(got["counted"]["funded"]), got["counted"]["facilities"]) == (sum(e.funded for e in mine), len(mine))
    for k in ("commitment", "funded", "undrawn"):
        assert sum(Decimal(got[c][k]) for c in pb.COUNTS) == Decimal(got["all"][k])
    assert {r["g4_note"] for r in got.values()} == {x.G4_NOTES["v2"]} and "watch" not in got["all"]
    with pytest.raises(ValueError, match=r"counted issuers not in the watchlist: \[47111\]"):
        pb.totals(config, states, book, counted={1124198, 47111})


def test_an_empty_watch_state_shows_zero(config):
    states = pb.watch_states(result(ISSUERS[:2]))
    got = {r["watch"]: r for r in pb.totals(config, states, x.generate(config, states))}
    assert got["off"]["issuers"] == 0 and got["off"]["funded"] == "0"


def test_an_issuer_outside_every_part_is_refused(config):
    states = pb.watch_states(result())
    states[1124198] = replace(states[1124198], watch="maybe")
    with pytest.raises(ValueError, match="totals do not reconcile on issuers"):
        pb.totals(config, states, x.generate(config, states))


def test_totals_refuse_a_book_that_does_not_match(config):
    states = pb.watch_states(result())
    book = x.generate(config, states)
    with pytest.raises(ValueError, match="reconcile with the detail"):
        pb.totals(config, states, book + x.book(config, 42))


def test_the_csv_header_is_the_first_line(config):
    states = pb.watch_states(result())
    text = pb.csv_text(pb.TOTAL_FIELDS, pb.totals(config, states, x.generate(config, states)))
    assert text.splitlines()[0] == ",".join(pb.TOTAL_FIELDS) and text.splitlines()[0].startswith("simulated,")


# the command


def test_the_command_prints_writes_and_logs(tmp_path, monkeypatch, capsys, config):
    log, pin = logged(tmp_path, result())
    monkeypatch.setattr(pb, "APPROVED_WATCHLIST", pin)
    out, tot, ev = tmp_path / "d.csv", tmp_path / "t.csv", tmp_path / "ev.jsonl"
    code = cli.main(["portfolio", "exposures", "--watchlist-log", str(log), "--write", str(out),
                     "--totals-write", str(tot), "--log", str(ev)])  # fmt: skip
    printed = capsys.readouterr().out
    assert code == 0 and printed.startswith(x.BANNER) and "D-164" in printed and "not assessed" in printed
    detail = list(csv.DictReader(out.open()))
    totals = list(csv.DictReader(tot.open()))
    assert all(r["simulated"] == "true" for r in detail + totals) and totals[-1]["watch"] == "all"
    (e,) = runlog.read_log(ev)
    assert e["command"] == "portfolio exposures" and e["as_of"] == "2026-11-28"
    r = e["result"]
    assert r["watchlist_entry"] == pin.entry_id and r["config_sha256"] == config.sha256 and r["simulated"] is True
    import hashlib

    assert r["detail_sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
    assert r["totals_sha256"] == hashlib.sha256(tot.read_bytes()).hexdigest()
    assert e["inputs"]["config"]["sha256"] == config.sha256


def test_the_command_refuses_an_unapproved_config_or_watchlist(tmp_path, monkeypatch, capsys):
    log, pin = logged(tmp_path, result())
    bad = tmp_path / "exposures.toml"
    bad.write_text(x.CONFIG.read_text().replace("seed = 20261216", "seed = 1"))
    monkeypatch.setattr(pb, "APPROVED_WATCHLIST", pin)
    assert cli.main(["portfolio", "exposures", "--watchlist-log", str(log), "--config", str(bad)]) == cli.EXIT_NOT_FOUND
    assert "not the approved one" in capsys.readouterr().err
    monkeypatch.setattr(pb, "APPROVED_WATCHLIST", pb.Pin(pin.entry_id, "0" * 64, pin.as_of, pin.command))
    assert cli.main(["portfolio", "exposures", "--watchlist-log", str(log)]) == cli.EXIT_NOT_FOUND
    assert "not the approved watchlist" in capsys.readouterr().err


REAL_LOG = Path("outputs/run_log.jsonl")


@pytest.mark.skipif(not REAL_LOG.exists(), reason="the run log is local data")
def test_the_real_pinned_watchlist_gives_21_issuers(config):
    states = pb.watch_states(pb.pinned_watchlist(REAL_LOG)["result"])
    assert len(states) == 21 and 47111 not in states
    got = {r["watch"]: r["issuers"] for r in pb.totals(config, states, x.generate(config, states))}
    assert got == {"on": 1, "indeterminate": 9, "off": 1, "not assessed": 10, "all": 21}
