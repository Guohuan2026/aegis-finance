"""M4 on design v2 (M6 increment 2; D-237, Codex BAN): the treasury table, the SIMULATED book and the Power BI export
rebuilt on the pinned recount and each logged once. Synthetic files and logs, plus the real entries when this Mac has
them. ALPHA counts for G4; BETA is eligible but not counted; GAMMA is only admitted; Hershey is the reference."""

from __future__ import annotations

import csv
import fcntl
import hashlib
import json
from collections import Counter
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from aegis import cli, runlog
from aegis.app import views
from aegis.export import powerbi as pbi
from aegis.monitor import rules as mrules
from aegis.portfolio import book
from aegis.portfolio import exposures as x
from aegis.treasury import funding as tfu
from aegis.treasury import fx as tfx
from aegis.treasury import inputs as tin
from aegis.treasury import table as ttb
from aegis.universe import rank, rebuild, recount
from aegis.xbrl import filing as xbrl_filing
from tests.test_powerbi import DIMS
from tests.test_treasury_fx import filing, geo_fact
from tests.test_treasury_leverage import three
from tests.test_universe_design_v2 import clean  # noqa: F401 (a clean checkout and taxonomy)

CUTOFF = date(2026, 11, 28)
ISSUERS = [("33", "GAMMA CO", "3", "not assessed"), ("11", "ALPHA CO", "1", "on"),
           ("22", "BETA  CO", "2", "indeterminate")]  # fmt: skip
OWN = ("approvals", "defects", "hsy_zip", "issuer_rows", "manifest", "map", "ranked", "reviews")
READ = ("groups", "hsy_prior_zip", "monitor rules", "qa member_sum_pairs", "qa nil_captions", "round", "rules",
        "treasury map")  # fmt: skip
SAME_AS = {"map": tin.MAP, "issuer_rows": Path("data/curated/treasury_issuer_rows.csv"), "monitor rules": pbi.RULES}


def ten_ks(cik) -> list[rank.TenK]:
    return [rank.TenK(f"{int(cik):010d}-{y}-000001", date(1999 + y, 12, 31), date(2000 + y, 2, 17),
                      datetime(2000 + y, 2, 17, 21, 5, tzinfo=UTC)) for y in (26, 25, 24)]  # fmt: skip


def read_twice(cik: int, name: str, zips: list[Path]) -> list[dict]:
    """The two 10-Ks the monitor read, as the recount logs them."""
    first = tin.choose(cik, name, zips, ten_ks(cik), CUTOFF)
    second = tin.choose(cik, name, [z for z in zips if z != first.zip], ten_ks(cik), CUTOFF)
    return [{"cik": c.cik, "accession": c.accession, "zip": c.zip.name, "accepted": c.accepted, "filed": c.filed,
             "usable_from": c.usable_from} for c in (first, second)]  # fmt: skip


def world(tmp_path: Path, monkeypatch, change=lambda result, record: None) -> SimpleNamespace:
    """A project with one logged recount of three admitted issuers, its gate round and every file it read."""
    files, log = tmp_path / "files", tmp_path / "log.jsonl"
    files.mkdir()
    inputs = {name: files / f"{name.replace(' ', '_')}.csv" for name in (*OWN, *READ, "db")}
    for name, path in inputs.items():
        path.write_bytes(SAME_AS[name].read_bytes() if name in SAME_AS else name.encode())
    inputs["ranked"].write_text("position,tier,cik,name,sic_group\n1,primary,11,ALPHA CO,D manufacturing\n"
                                "2,primary,22,BETA CO,F-G trade\n3,primary,33,GAMMA CO,D manufacturing\n")  # fmt: skip
    rows, filings, judged = [], [], [{"position": 4, "cik": 44, "verdict": "fail", "zips": []}]
    for cik, name, position, watch in [*ISSUERS, ("47111", "Hershey", "", "indeterminate")]:
        zips = [files / f"f__{k.accession}-xbrl.zip" for k in ten_ks(cik)]
        for z in zips:
            z.write_bytes(z.name.encode())
        filings += read_twice(int(cik), name, zips)
        rows += [{"cik": cik, "name": name, "position": position, "tier": "primary", "counted": "yes" if cik == "11"
                  else "no", "reference": "yes" if cik == "47111" else "no", "watch": watch,
                  "watch_why": f"why {watch}", "signal": s, "dimension": DIMS[s],
                  "state": "fired" if watch == "on" else "unavailable", "accession": filings[-2]["accession"],
                  "prior_accession": filings[-1]["accession"], "proxy": "no", "bound": "", "why": ""}
                 for s in mrules.SIGNALS]  # fmt: skip
        if cik != "47111":
            judged.append({"position": int(position), "cik": int(cik), "verdict": "cleared" if cik == "22" else
                           "admitted", "zips": [{"path": str(z), "accession": z.name[3:23], "status": "pass",
                           "sha256": hashlib.sha256(z.read_bytes()).hexdigest()} for z in zips]})  # fmt: skip
    record = {"design": "v2", "issuers": judged}
    equal = ttb.Compared("cash", Decimal(1), Decimal(1), True, "", "cash = cash")
    result = {"design": "v2", "rows": rows, "filings": filings, "count": {"counted": [11], "status": "met"},
              "policy_sha256": mrules.policy_sha256(), "hershey_check": {"fiscal_year": 2025, "checks": [equal]},
              "exit": 0}  # fmt: skip
    change(result, record)
    inputs["round"].write_text(json.dumps(record))
    monkeypatch.setattr(runlog, "LOG", log)
    first = runlog.evidence("monitor watchlist", 47111, CUTOFF, {}, {}, {"exit": 4}, log=log)
    monkeypatch.setattr(recount, "V1_RECOUNT", first)
    monkeypatch.setattr(recount, "V1_RESULT", runlog.read_log(log)[0]["result_sha256"])
    config = {"history_as_of": CUTOFF}
    e = runlog.result_of(runlog.evidence("monitor watchlist", 47111, CUTOFF, inputs, config, result, log=log), log)
    monkeypatch.setattr(book, "RECOUNT_V2", book.Pin(e["entry_id"], e["result_sha256"], e["as_of"], e["command"]))

    years = dict(zip(("26", "25", "24"), three(), strict=True))
    monkeypatch.setattr(cli.universe_filings, "issuer_ten_ks", lambda cik, raw: ten_ks(cik))
    monkeypatch.setattr(xbrl_filing, "load_zip", lambda path, cache, manifest: filing(geo_fact(tfx.US, 2650)))
    monkeypatch.setattr(tin, "extract", lambda f, measures, *, accession, **k: years[accession[11:13]])
    monkeypatch.setattr(cli, "_hershey_check", lambda args: ([equal], 2025, {"hsy_zip": args.hsy_zip}))
    own = [part for name in OWN for part in (f"--{name.replace('_', '-')}", str(inputs[name]))]
    both, out = ["--watchlist-log", str(log)], tmp_path / "out"
    commands = {
        rebuild.TABLE: ["treasury", "table", "--design", "v2", *own, "--write", str(out / "table.csv")],
        rebuild.BOOK: ["portfolio", "exposures", "--design", "v2", *both, "--write", str(out / "book.csv"),
                       "--totals-write", str(out / "totals.csv")],
        rebuild.EXPORT: ["export", "powerbi", "--design", "v2", *both, "--ranked", str(inputs["ranked"]), "--out",
                         str(out / "powerbi_v2")],
    }  # fmt: skip
    return SimpleNamespace(log=log, inputs=inputs, entry=e, out=out, commands=commands, tmp=tmp_path)


@pytest.fixture
def w(tmp_path, monkeypatch, clean):  # noqa: F811
    return world(tmp_path, monkeypatch)


def run(w, command: str, *extra: str, log=True) -> int:
    return cli.main([*w.commands[command], *(("--log", str(w.log)) if log else ()), *extra])


def new_entries(w) -> list[dict]:
    return list(runlog.read_log(w.log))[2:]


# --- what is read ----------------------------------------------------------------------------------------------


def test_the_pin_is_the_one_recount():
    p = book.RECOUNT_V2
    assert p.entry_id.startswith("8c6233959439") and p.result_sha256.startswith("67c6bcd87e02")
    assert (p.as_of, p.command) == ("2026-11-28", "monitor watchlist")


def test_the_admitted_issuers_come_from_the_recount_and_its_round(w):
    entry, issuers = rebuild.universe(w.log)
    assert entry["entry_id"] == w.entry["entry_id"]
    assert [(a.position, a.cik, a.name, a.counted) for a in issuers] == [
        (1, 11, "ALPHA CO", True), (2, 22, "BETA CO", False), (3, 33, "GAMMA CO", False)]  # fmt: skip
    assert [z.name[14:16] for z in issuers[1].zips] == ["26", "25", "24"]  # every filing its round judged
    assert [f["accession"][11:13] for f in issuers[1].filings] == ["26", "25"]  # the two the monitor read


@pytest.mark.parametrize("name", [*OWN, *READ])
def test_a_file_changed_since_the_recount_is_refused(w, name):
    w.inputs[name].write_bytes(w.inputs[name].read_bytes() + b"\n")
    with pytest.raises(ValueError, match=rf"not what the recount read: .*{name} "):
        rebuild.universe(w.log)
    w.inputs[name].unlink()
    with pytest.raises(ValueError, match=f"not what the recount read: .*{name} "):
        rebuild.universe(w.log)


def test_only_the_database_may_differ(w):
    w.inputs["db"].write_bytes(b"new rates")  # D-236; the Hershey check reads it and runs again
    assert len(rebuild.universe(w.log)[1]) == 3


def test_the_commands_own_file_is_the_one_compared(w):
    other = w.tmp / "other.csv"
    other.write_text("another list")
    with pytest.raises(ValueError, match=r"not what the recount read: ranked .*other.csv"):
        rebuild.universe(w.log, {"ranked": other})
    other.write_bytes(w.inputs["ranked"].read_bytes())
    w.inputs["ranked"].unlink()
    assert rebuild.universe(w.log, {"ranked": other})


def test_another_monitor_policy_is_refused(w, monkeypatch):
    monkeypatch.setattr(mrules, "policy_sha256", lambda: "0" * 64)
    with pytest.raises(ValueError, match="not what the recount read: the monitor policy"):
        rebuild.universe(w.log)


def test_a_filing_changed_since_the_gate_round_is_refused(w):
    zipped = w.inputs["round"].parent / "f__0000000022-24-000001-xbrl.zip"  # a third year: only the round names it
    zipped.write_bytes(b"other bytes")
    with pytest.raises(ValueError, match=r"CIK 22: f__0000000022-24-000001-xbrl.zip is not the filing the gate round"):
        rebuild.universe(w.log)
    zipped.unlink()
    with pytest.raises(ValueError, match=r"CIK 22: .* is not the filing"):
        rebuild.universe(w.log)


def verdict(cik, value):
    return lambda result, record: next(i for i in record["issuers"] if i["cik"] == cik).update(verdict=value)


@pytest.mark.parametrize("change", [
    verdict(33, "review"), verdict(44, "admitted"),
    lambda result, record: result["count"].update(counted=[11, 47111]),  # the reference never counts
    lambda result, record: result.update(filings=[f for f in result["filings"] if f["cik"] != 33]),
])  # fmt: skip
def test_the_issuers_must_be_the_ones_the_gate_round_admitted(tmp_path, monkeypatch, clean, change):  # noqa: F811
    with pytest.raises(ValueError, match="not the ones its gate round admitted"):
        rebuild.universe(world(tmp_path, monkeypatch, change).log)


def test_every_10k_read_must_be_the_recounts_or_its_rounds(w):
    issuers = rebuild.universe(w.log)[1]
    good = []
    for a in issuers:
        third = {"cik": a.cik, "accession": f"{a.cik:010d}-24-000001", "zip": a.zips[2].name}
        good += [*a.filings, third]
    rebuild.require_filings(issuers, good)
    edited = lambda n, **k: [f | k if i == n else f for i, f in enumerate(good)]  # noqa: E731
    for read in (
        edited(3, accession="0000000022-26-000002"),  # another latest 10-K
        edited(4, accession="0000000022-25-000002"),  # another prior year
        edited(4, usable_from="2026-01-02T21:00:00+00:00"),  # the same filing with other times
        edited(5, zip="f__0000000022-23-000001-xbrl.zip"),  # a third year the round did not judge
        [good[0], good[1], good[2], good[4], good[3], *good[5:]],  # another order
        good[:5] + good[6:],  # the third year is missing
        [f for f in good if f["cik"] != 22],
    ):
        with pytest.raises(ValueError, match="CIK 22: the 10-Ks read are not"):
            rebuild.require_filings(issuers, read)


# --- each output once ------------------------------------------------------------------------------------------


def put(w, command: str, *, commit="c" * 40, state="clean", as_of=CUTOFF, monkeypatch, **result) -> None:
    with monkeypatch.context() as m:
        m.setattr(cli.runlog.runrecord, "code_version", lambda *a: {"state": state, "commit": commit})
        runlog.evidence(command, 47111, as_of, {}, {}, rebuild.bound(w.entry) | {"exit": 0} | result, log=w.log)


def test_the_logged_outputs_are_found_by_command(w, monkeypatch):
    assert rebuild.logged(w.log) == {}
    runlog.evidence(rebuild.TABLE, 47111, CUTOFF, {}, {}, {"exit": 0, "rows": []}, log=w.log)  # v1's: not counted
    assert rebuild.logged(w.log) == {}
    put(w, rebuild.TABLE, monkeypatch=monkeypatch)
    put(w, rebuild.BOOK, monkeypatch=monkeypatch)
    assert set(rebuild.logged(w.log)) == {rebuild.TABLE, rebuild.BOOK}


@pytest.mark.parametrize(("more", "said"), [
    ({}, "treasury table is logged twice"),
    ({"command": rebuild.BOOK, "watchlist_entry": "f" * 64}, "portfolio exposures was not built from the pinned"),
    ({"command": rebuild.BOOK, "watchlist_result_sha256": "f" * 64}, "was not built from the pinned recount"),
    ({"command": rebuild.BOOK, "exit": 5}, "not a clean, finished run at 2026-11-28"),
    ({"command": rebuild.BOOK, "state": "dirty"}, "not a clean, finished run"),
    ({"command": rebuild.BOOK, "as_of": date(2026, 11, 27)}, "not a clean, finished run"),
    ({"command": rebuild.BOOK, "commit": "d" * 40}, "come from different commits"),
])  # fmt: skip
def test_a_log_with_a_wrong_or_second_output_is_refused(w, monkeypatch, capsys, more, said):
    put(w, rebuild.TABLE, monkeypatch=monkeypatch)
    more = {"command": rebuild.TABLE} | more
    put(w, more.pop("command"), monkeypatch=monkeypatch, **more)
    with pytest.raises(ValueError, match=said):
        rebuild.logged(w.log)
    before = w.log.read_bytes()
    assert run(w, rebuild.EXPORT) == cli.EXIT_NOT_FOUND and said in capsys.readouterr().err
    assert w.log.read_bytes() == before and not w.out.exists()


@pytest.mark.parametrize(("old", "new", "said"), [
    ('"admitted, not counted"', '"admitted, and counted"', "the result no longer matches its hash"),
    ('"design": "v2", "detail_sha256"', '"design": "v1", "detail_sha256"', "the result no longer matches its hash"),
    ("c" * 40, "d" * 40, "the line no longer matches its id"),
])  # fmt: skip
def test_an_edited_output_in_the_log_is_refused(w, old, new, said):
    assert run(w, rebuild.BOOK) == 0
    *before, last = w.log.read_text().splitlines()
    assert old in last
    w.log.write_text("\n".join([*before, last.replace(old, new, 1)]) + "\n")
    with pytest.raises(ValueError, match=said):
        rebuild.logged(w.log)


def test_no_edit_hides_a_logged_output_or_makes_one_up(w, capsys):
    """Every line is checked before one is picked by its command (Codex BAP1)."""
    for command in (rebuild.TABLE, rebuild.BOOK):
        assert run(w, command) == 0
    good = w.log.read_text()
    *before, table, held = good.splitlines()
    fields = json.loads(held)
    made_up = {k: fields[k] for k in ("command", "as_of", "code", "result", "result_sha256")}
    start = {"event": "started", "seq": 3}
    start["entry_id"] = runlog.entry_id_of(start)
    finish = {"event": "finished", "outcome": "shown", "entry_id": start["entry_id"]}
    for lines, said in (
        ([*before, table.replace('"command": "treasury table"', '"command": "treasury check"'), held], "its id"),
        ([*before, held], "or a line before it is missing"),  # the table's line is gone
        ([*before, json.dumps(start), json.dumps(made_up | finish)], "exposures is not an evidence line"),
    ):
        w.log.write_text("\n".join(lines) + "\n")
        for command in rebuild.COMMANDS:
            assert run(w, command) == cli.EXIT_NOT_FOUND
            assert said in capsys.readouterr().err, command
    w.log.write_text(good)
    assert set(rebuild.logged(w.log)) == {rebuild.TABLE, rebuild.BOOK}


def test_an_edited_input_hash_in_the_recount_is_refused(w):
    """The gate round and its logged hash changed together: only the line's id shows it (Codex BAO1)."""
    w.inputs["round"].write_text(w.inputs["round"].read_text().replace('"fail"', '"skip"'))
    digest = hashlib.sha256(w.inputs["round"].read_bytes()).hexdigest()
    w.log.write_text(w.log.read_text().replace(w.entry["inputs"]["round"]["sha256"], digest))
    with pytest.raises(ValueError, match="the line no longer matches its id"):
        rebuild.universe(w.log)


def test_the_three_outputs_are_logged_once_each_from_one_commit(w, capsys):
    for command in rebuild.COMMANDS:
        assert run(w, command) == 0, capsys.readouterr().err
    printed = capsys.readouterr().out
    entries = new_entries(w)
    assert [e["command"] for e in entries] == list(rebuild.COMMANDS)
    assert {(e["code"]["commit"], e["as_of"]) for e in entries} == {("c" * 40, "2026-11-28")}
    for e in entries:
        assert rebuild.bound(w.entry).items() <= e["result"].items()
    before, files = w.log.read_bytes(), {p: p.read_bytes() for p in w.out.rglob("*") if p.is_file()}
    for command in rebuild.COMMANDS:
        assert run(w, command) == 0
        assert f"design v2's {command} is already logged and stands" in capsys.readouterr().out
    assert w.log.read_bytes() == before and all(p.read_bytes() == b for p, b in files.items())

    table, held, export = (e["result"] for e in entries)
    assert [(i["cik"], i["counted"]) for i in table["issuers"]] == [(11, True), (22, False), (33, False)]
    assert {r["cik"] for r in table["rows"]} == {"11", "22", "33"} and len(table["filings"]) == 9
    assert table["hershey_check"]["checks"] and "--check" not in entries[0]["config"]["argv"]  # always runs
    assert list(csv.DictReader((w.out / "table.csv").open())) == table["rows"]
    assert "3 admitted issuers of design v2's recount" in printed and "1 of them counted for G4" in printed
    assert "  1+ ALPHA CO" in printed and "  2  BETA CO" in printed and "  3  GAMMA CO" in printed
    assert hashlib.sha256((w.out / "book.csv").read_bytes()).hexdigest() == held["detail_sha256"]
    assert held["g4_note"] == x.G4_NOTES["v2"] == export_manifest(w)["g4_note"]
    assert "a loss estimate. G4 passed under amended design v2 (D-231) after failing twice under v1" in printed
    assert "admitted, not counted" in printed and "G4 failed" not in printed
    assert export["sources"]["treasury"]["entry_id"] == entries[0]["entry_id"]
    assert export["sources"]["exposures"]["entry_id"] == entries[1]["entry_id"]
    assert export["sources"]["watchlist"]["entry_id"] == w.entry["entry_id"]


def export_manifest(w) -> dict:
    return json.loads((w.out / "powerbi_v2" / "manifest.json").read_text())


def test_the_book_splits_into_counted_and_only_admitted(w):
    assert run(w, rebuild.BOOK) == 0
    (entry,) = new_entries(w)
    held = entry["result"]
    count, watch = ({r[k]: r for r in held[t]} for k, t in (("count", "totals_by_count"), ("watch", "totals")))
    assert list(count) == ["counted", "admitted, not counted", "all"]
    assert [count[k]["issuers"] for k in count] == [1, 2, 3]  # BETA is eligible and still not counted
    for amount in ("commitment", "funded", "undrawn"):
        of = lambda ciks: sum(Decimal(r[amount]) for r in held["rows"] if r["cik"] in ciks)  # noqa: E731, B023
        assert Decimal(count["counted"][amount]) == of({11}) > 0
        assert Decimal(count["admitted, not counted"][amount]) == of({22, 33}) > 0
        parts = [sum(Decimal(r[amount]) for k, r in split.items() if k != "all") for split in (count, watch)]
        assert parts == [Decimal(count["all"][amount])] * 2 == [Decimal(watch["all"][amount])] * 2


def test_the_export_and_the_app_keep_counted_and_admitted_apart(w):
    for command in rebuild.COMMANDS:
        run(w, command)
    e = runlog.result_of(new_entries(w)[-1]["entry_id"], w.log)
    ex = views.load(w.out / "powerbi_v2", w.log, book.Pin(e["entry_id"], e["result_sha256"], e["as_of"], e["command"]))
    flags = {i["name"]: (i["admitted"], i["monitor_eligible"], i["final_count"]) for i in ex.tables["dim_issuer"]}
    assert flags == {"ALPHA CO": (True, True, True), "BETA  CO": (True, True, False),
                     "GAMMA CO": (True, False, False), "Hershey": (False, True, False)}  # fmt: skip
    q, by = views.quality(ex), views.book(ex)["by_count"]
    assert (q["admitted"], q["eligible"], q["final_count"]) == (3, 2, 1)
    assert [(r["count"], r["issuers"]) for r in by] == [("counted", 1), ("admitted, not counted", 2), ("all", 3)]
    assert views.watchlist(ex)["banner"][1] == x.G4_NOTES["v2"]
    old = ("G4 failed", *(pin.entry_id[:12] for pin in pbi.pinned_sources().values()))
    for path in (w.out / "powerbi_v2").iterdir():
        assert not any(o.encode() in path.read_bytes() for o in old), path.name


def test_nothing_shown_with_the_export_names_one_design_only():
    v1 = ("G4 failed", "21 admitted", *(pin.entry_id[:12] for pin in pbi.pinned_sources().values()))
    shown = {"dictionary": pbi.dictionary(), "page": Path("src/aegis/app/page.py").read_text(),
             "tables": " ".join(t.description for t in pbi.SCHEMA)}  # fmt: skip
    for name, text in shown.items():
        assert not [o for o in v1 if o in text], name
    assert "outputs/powerbi_v2" in shown["dictionary"]


@pytest.mark.parametrize("when", ["before the line", "after the line"])
def test_an_interrupted_run_is_recovered_without_a_second_entry(w, monkeypatch, capsys, when):
    real = cli._evidence

    def stopped(*args, **kw):
        if when == "after the line":
            assert real(*args, **kw) == 0
        raise RuntimeError("stopped")

    for n, command in enumerate(rebuild.COMMANDS):
        with monkeypatch.context() as m:
            m.setattr(cli, "_evidence", stopped)
            with pytest.raises(RuntimeError, match="stopped"):
                run(w, command)
        assert len(new_entries(w)) == n + (when == "after the line")
        files = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in w.out.rglob("*") if p.is_file()}
        assert files  # the run had written its files
        assert run(w, command) == 0
        assert [e["command"] for e in new_entries(w)] == list(rebuild.COMMANDS[: n + 1])
        assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in files} == files  # kept, not written again
        assert not [p.name for p in w.out.iterdir() if p.name.startswith(".")]  # no temporary folder left
    capsys.readouterr()


def test_a_checkout_that_changes_during_the_run_logs_nothing(w, monkeypatch, capsys, clean):  # noqa: F811
    for n, command in enumerate(rebuild.COMMANDS):
        states = iter([clean, clean | {"commit": "d" * 40}, clean | {"commit": "d" * 40}])
        with monkeypatch.context() as m:
            m.setattr(cli.runlog.runrecord, "code_version", lambda *a, _s=states: next(_s))
            assert run(w, command) == cli.EXIT_QA_FAILED
        assert "the checkout changed during the run" in capsys.readouterr().err and len(new_entries(w)) == n
        assert run(w, command) == 0 and len(new_entries(w)) == n + 1


def test_a_dirty_or_another_commit_is_refused_before_any_work(w, monkeypatch, capsys, clean):  # noqa: F811
    monkeypatch.setitem(clean, "state", "dirty")
    assert run(w, rebuild.TABLE) == cli.EXIT_NOT_FOUND
    assert "from a clean commit only; the checkout is dirty" in capsys.readouterr().err
    monkeypatch.setitem(clean, "state", "clean")
    assert run(w, rebuild.BOOK) == 0
    monkeypatch.setitem(clean, "commit", "d" * 40)
    before = {p for p in w.out.rglob("*")}
    assert run(w, rebuild.TABLE) == cli.EXIT_NOT_FOUND
    assert "portfolio exposures was logged from commit ccccccc, and this is ddddddd" in capsys.readouterr().err
    assert {p for p in w.out.rglob("*")} == before and len(new_entries(w)) == 1


def test_only_one_design_v2_run_at_a_time_and_only_in_the_projects_log(w, capsys):
    with open(w.tmp / "design_v2_recount.lock", "a") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        assert run(w, rebuild.TABLE) == cli.EXIT_NOT_FOUND
        alias = w.tmp / "elsewhere" / "log.jsonl"  # another name for the same log takes the same lock (Codex BAO1)
        alias.parent.mkdir()
        alias.symlink_to(w.log)
        assert cli.main([*w.commands[rebuild.TABLE], "--log", str(alias)]) == cli.EXIT_NOT_FOUND
    assert capsys.readouterr().err.count("another design v2 run is using the run log") == 2
    other = w.tmp / "other.jsonl"
    other.write_bytes(w.log.read_bytes())
    for command in rebuild.COMMANDS:
        assert cli.main([*w.commands[command], "--log", str(other)]) == cli.EXIT_NOT_FOUND
    assert run(w, rebuild.BOOK, "--watchlist-log", str(other)) == cli.EXIT_NOT_FOUND
    assert "read from and logged in one run log" in capsys.readouterr().err
    assert new_entries(w) == [] and other.read_bytes() == w.log.read_bytes()


def test_the_export_waits_for_the_table_and_the_book(w, capsys):
    assert run(w, rebuild.EXPORT) == cli.EXIT_NOT_FOUND
    assert "design v2's treasury table and portfolio exposures must be logged first" in capsys.readouterr().err
    run(w, rebuild.TABLE)
    assert run(w, rebuild.EXPORT) == cli.EXIT_NOT_FOUND
    assert "design v2's portfolio exposures must be logged first" in capsys.readouterr().err
    assert not (w.out / "powerbi_v2").exists() and len(new_entries(w)) == 1


@pytest.mark.parametrize("found", [
    ttb.Compared("cash", Decimal(1), Decimal(2), False, "", "cash = cash"),  # fails
    ttb.Compared("cash", Decimal(3), Decimal(3), True, "", "cash = cash"),  # holds, on other figures than the recount's
])  # fmt: skip
def test_hersheys_check_must_give_the_recounts_results(w, monkeypatch, capsys, found):
    monkeypatch.setattr(cli, "_hershey_check", lambda args: ([found], 2025, {}))
    for log in (True, False):
        assert run(w, rebuild.TABLE, log=log) == cli.EXIT_QA_FAILED
        assert "nothing is written or logged" in capsys.readouterr().err
    assert new_entries(w) == [] and not w.out.exists()


def test_a_failed_hershey_check_is_refused_even_if_the_recount_had_it(tmp_path, monkeypatch, clean):  # noqa: F811
    failing = ttb.Compared("cash", Decimal(1), Decimal(2), False, "", "cash = cash")
    w = world(tmp_path, monkeypatch, lambda result, record: result["hershey_check"].update(checks=[failing]))
    monkeypatch.setattr(cli, "_hershey_check", lambda args: ([failing], 2025, {}))
    assert run(w, rebuild.TABLE) == cli.EXIT_QA_FAILED
    assert new_entries(w) == [] and not w.out.exists()


def test_another_date_or_a_check_that_cannot_run_logs_nothing(w, monkeypatch, capsys):
    assert run(w, rebuild.TABLE, "--as-of", "2026-06-30") == cli.EXIT_NOT_FOUND
    assert "design v2 is built at the cutoff 2026-11-28 only" in capsys.readouterr().err
    assert run(w, rebuild.TABLE, "--history-as-of", "2026-06-30") == cli.EXIT_NOT_FOUND
    assert "Hershey's history must be as of 2026-11-28, as in the recount" in capsys.readouterr().err
    monkeypatch.setattr(cli, "_hershey_check", lambda args: cli.EXIT_NOT_FOUND)
    assert run(w, rebuild.TABLE) == cli.EXIT_NOT_FOUND
    assert new_entries(w) == [] and not w.out.exists()


def test_the_table_refuses_another_filing_or_file(w, monkeypatch, capsys):
    no_time = lambda k: rank.TenK(k.accession, k.year_end, k.filed, None)  # noqa: E731
    for changed in (lambda ks: [no_time(ks[0]), *ks[1:]], lambda ks: [ks[0], no_time(ks[1]), ks[2]]):
        with monkeypatch.context() as m:  # the index now gives one filing another time
            m.setattr(cli.universe_filings, "issuer_ten_ks", lambda cik, raw, _c=changed: _c(ten_ks(cik)))
            assert run(w, rebuild.TABLE) == cli.EXIT_NOT_FOUND
        assert "CIK 11: the 10-Ks read are not the ones" in capsys.readouterr().err
    assert run(w, rebuild.TABLE, "--defects", str(w.inputs["reviews"])) == cli.EXIT_NOT_FOUND
    assert "not what the recount read: defects" in capsys.readouterr().err
    assert new_entries(w) == [] and not w.out.exists()


def test_a_changed_taxonomy_snapshot_is_refused(w, monkeypatch, capsys):
    monkeypatch.setattr(cli.xbrl_taxonomy, "verify", lambda cache, manifest: ["us-gaap-2025.xsd"])
    assert run(w, rebuild.TABLE) == cli.EXIT_QA_FAILED
    assert "taxonomy snapshot does not match its manifest" in capsys.readouterr().err and new_entries(w) == []


def test_the_table_takes_design_v2s_list_and_holds_its_own_files_to_the_recount(monkeypatch, capsys):
    seen = {}

    def universe(log, given):
        seen.update(given, log=log)
        raise ValueError("stop here")

    monkeypatch.setattr(rebuild, "universe", universe)
    assert cli.main(["treasury", "table", "--design", "v2"]) == cli.EXIT_NOT_FOUND
    assert "stop here" in capsys.readouterr().err and set(seen) == {*OWN, "log"} and seen["log"] == runlog.LOG
    lists = (cli.universe_filings.RANKED_V2, cli.universe_filings.APPROVALS_V2)
    assert (seen["ranked"], seen["approvals"]) == lists and seen["map"] == tin.MAP


def test_without_a_log_the_commands_are_a_trial(w, monkeypatch, capsys, clean):  # noqa: F811
    monkeypatch.setitem(clean, "state", "dirty")
    assert run(w, rebuild.TABLE, log=False) == run(w, rebuild.BOOK, log=False) == 0
    assert new_entries(w) == [] and (w.out / "table.csv").exists()
    assert run(w, rebuild.EXPORT, log=False) == cli.EXIT_NOT_FOUND  # it needs the two logged ones
    monkeypatch.setitem(clean, "state", "clean")
    for command in rebuild.COMMANDS:  # the logged runs keep the trial's files, which are the same
        assert run(w, command) == 0
    folder = w.out / "powerbi_v2"
    files = {p.name: p.read_bytes() for p in folder.iterdir()}
    for p in folder.iterdir():
        p.unlink()
    folder.rmdir()
    monkeypatch.setitem(clean, "commit", "d" * 40)  # a later commit makes the lost folder again, without a second entry
    assert run(w, rebuild.EXPORT, log=False) == 0 and len(new_entries(w)) == 3
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == files
    capsys.readouterr()


def test_an_output_made_again_must_be_the_logged_one(w, monkeypatch, capsys):
    for command in rebuild.COMMANDS:
        assert run(w, command) == 0
    w.out.rename(w.tmp / "lost")
    rows, join, build = ttb.issuer_rows, book.join, pbi.build
    later = {  # code that has changed since: one figure, one label and one name differ
        rebuild.TABLE: (ttb, "issuer_rows", lambda *a: [r | {"why": "x"} for r in rows(*a)]),
        rebuild.BOOK: (book, "join", lambda *a: [r | {"watch_why": "x"} for r in join(*a)]),
        rebuild.EXPORT: (pbi, "build", lambda *a: (t := build(*a)) | {"dim_issuer": [
            r | {"name": "x"} for r in t["dim_issuer"]]}),
    }  # fmt: skip
    there = lambda: {p.name for p in w.out.rglob("*")} if w.out.exists() else set()  # noqa: E731
    for command, (module, name, changed) in later.items():
        before = there()
        with monkeypatch.context() as m:
            m.setattr(module, name, changed)
            assert run(w, command, log=False) == cli.EXIT_NOT_FOUND
        assert "is not the " in (said := capsys.readouterr().err) and "written" in said, command
        assert there() == before
        assert run(w, command, log=False) == 0  # the code that logged it writes the same files again
    same = lambda folder: {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}  # noqa: E731
    assert same(w.out) == same(w.tmp / "lost") and len(new_entries(w)) == 3


@pytest.mark.parametrize(("field", "edit", "good"), [
    ("value_unrounded", lambda t: f"{t}00" if "." in t else f"{t}.000", True),  # the same number in another text
    ("value_unrounded", lambda t: str(Decimal(t) + 1), False),
    ("value_unrounded", lambda t: "", False),
    ("value_unrounded", lambda t: "NaN", False),
    ("value", lambda t: f"{t}.0", False),  # every other field stays exact
])  # fmt: skip
def test_a_table_made_again_is_compared_by_number_and_written_as_logged(w, monkeypatch, capsys, field, edit, good):
    """A filing may tag one amount twice, as 3,019 million and as 3.019 billion, so its text could differ (L159)."""
    assert run(w, rebuild.TABLE) == 0
    path, rows = w.out / "table.csv", ttb.issuer_rows
    logged = path.read_bytes()
    path.unlink()

    def later(*args):
        got = rows(*args)
        one = next(r for r in got if r["available"] == "yes" and "." not in r["value"])
        one[field] = edit(one[field])
        return got

    monkeypatch.setattr(ttb, "issuer_rows", later)
    assert run(w, rebuild.TABLE, log=False) == (0 if good else cli.EXIT_NOT_FOUND)
    assert path.read_bytes() == logged if good else not path.exists()
    assert ("is not the one logged" in capsys.readouterr().err) is not good and len(new_entries(w)) == 1


def test_a_blank_figure_is_not_a_zero(w, monkeypatch, capsys):
    assert run(w, rebuild.TABLE) == 0
    rows = ttb.issuer_rows
    zero = lambda *a: [r | {"value_unrounded": r["value_unrounded"] or "0"} for r in rows(*a)]  # noqa: E731
    monkeypatch.setattr(ttb, "issuer_rows", zero)
    assert run(w, rebuild.TABLE, log=False) == cli.EXIT_NOT_FOUND
    assert "is not the one logged" in capsys.readouterr().err


def test_design_v2_writes_no_file_over_another(w, capsys):
    w.out.mkdir()
    old = w.out / "table.csv"
    old.write_text("an earlier output")
    assert run(w, rebuild.TABLE) == cli.EXIT_NOT_FOUND
    assert "table.csv exists with other content" in capsys.readouterr().err
    assert old.read_text() == "an earlier output" and new_entries(w) == []
    old.unlink()
    run(w, rebuild.TABLE)
    run(w, rebuild.BOOK)
    folder = w.out / "powerbi_v2"
    folder.mkdir()
    (folder / "manifest.json").write_text("{}")
    assert run(w, rebuild.EXPORT) == cli.EXIT_NOT_FOUND
    assert "powerbi_v2 exists with other content" in capsys.readouterr().err
    assert [p.name for p in folder.iterdir()] == ["manifest.json"]
    assert not [p.name for p in w.out.iterdir() if p.name.startswith(".")]
    assert len(new_entries(w)) == 2


def test_each_designs_defaults(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "_v2_output", lambda args, *a: seen.append((args.out, args.ranked)) or 0)
    monkeypatch.setattr(cli, "_export_powerbi", lambda args, *a: seen.append((args.out, args.ranked)) or 0)
    for design in ((), ("--design", "v1"), ("--design", "v2")):
        assert cli.main(["export", "powerbi", *design]) == 0
    v1 = (Path("outputs/powerbi"), Path("data/curated/universe_ranked.csv"))
    assert seen == [v1, v1, (Path("outputs/powerbi_v2"), Path("data/curated/universe_ranked_v2.csv"))]


def test_a_shared_issuer_has_the_same_facilities_in_both_books():
    config = x.read_config()
    few, more = (x.generate(config, ciks) for ciks in ([11, 22], [44, 22, 33, 11]))
    assert [e for e in more if e.cik in (11, 22)] == few and few


REAL = Path("outputs/run_log.jsonl")


@pytest.mark.skipif(not REAL.exists(), reason="the run log is local data")
def test_the_real_recount_and_v1s_book():
    states = book.watch_states(book.pinned_watchlist(REAL, book.RECOUNT_V2)["result"])
    counted = {int(c) for c in book.pinned_watchlist(REAL, book.RECOUNT_V2)["result"]["count"]["counted"]}
    assert (len(states), len(counted)) == (46, 23) and counted <= set(states) and 47111 not in states
    config = x.read_config()
    new = {r["facility_id"]: r for r in book.join(config, states, x.generate(config, states), x.G4_NOTES["v2"])}
    old = runlog.result_of(pbi.pinned_sources()["exposures"].entry_id, REAL)["result"]["rows"]
    assert len({r["cik"] for r in old}) == 21
    for r in old:  # the same simulated facilities and amounts for every issuer in both
        mine = new.pop(r["facility_id"])
        assert all(mine[k] == r[k] for k in x.CSV_FIELDS if k != "g4_note"), r["facility_id"]
    assert not {r["cik"] for r in new.values()} & {r["cik"] for r in old}


@pytest.mark.skipif(not REAL.exists(), reason="the run log is local data")
def test_the_three_real_outputs():
    done = rebuild.logged(REAL)
    assert set(done) == set(rebuild.COMMANDS)
    assert done[rebuild.EXPORT]["entry_id"] == views.EXPORTS["v2"].entry_id
    table, held, export = (done[c]["result"] for c in rebuild.COMMANDS)
    assert (len(table["rows"]), len(table["filings"])) == (4096, 138)
    assert [sum(i["counted"] is c for i in table["issuers"]) for c in (True, False)] == [23, 23]
    assert [(r["count"], r["issuers"], r["facilities"], r["commitment"]) for r in held["totals_by_count"]] == [
        ("counted", 23, 38, "7032900000"), ("admitted, not counted", 23, 38, "6169600000"),
        ("all", 46, 76, "13202500000")]  # fmt: skip
    assert {name: s["entry_id"] for name, s in export["sources"].items() if "entry_id" in s} == {
        "treasury": done[rebuild.TABLE]["entry_id"], "watchlist": book.RECOUNT_V2.entry_id,
        "exposures": done[rebuild.BOOK]["entry_id"]}  # fmt: skip
    key = lambda r: tuple(r[k] for k in ("cik", "tool", "figure", "stress", "bucket", "scope", "fiscal_year_end"))  # noqa: E731
    old = {key(r): r for r in runlog.result_of(pbi.pinned_sources()["treasury"].entry_id, REAL)["result"]["rows"]}
    new = {key(r): r for r in table["rows"] if r["cik"] in {k[0] for k in old}}
    assert set(new) == set(old) and len(old) == 1871  # every row of v1's 21 issuers, and no other for them
    changed = [(k[0], f) for k, r in old.items() for f in r if new[k][f] != r[f]]
    assert Counter(changed) == {("104169", "proxy"): 2, ("1050915", "proxy"): 3, ("860730", "proxy"): 6}  # D-218's fix


@pytest.mark.skipif(not (REAL.exists() and cli.HSY_REFERENCE_ZIP.exists()), reason="the SEC snapshots are local data")
def test_the_one_text_a_later_run_writes_another_way():
    """L159: Tenet tags its cash at the end of 2024 as 3,019 million and as 3.019 billion. The logged table took the
    second; the reader now takes the first in the document. The number is the same."""
    row = next(r for r in rebuild.logged(REAL)[rebuild.TABLE]["result"]["rows"]
               if (r["cik"], r["figure"], r["fiscal_year_end"]) == ("70318", "usable_cash", "2024-12-31"))  # fmt: skip
    name = f"Archives__edgar__data__70318__{row['accession'].replace('-', '')}__{row['accession']}-xbrl.zip"
    (path,) = Path("data/raw/sec").glob(f"*/*/{name}")
    got = tin.extract(xbrl_filing.load_zip(path), tin.read_map(), cik=70318, accession=row["accession"])
    cash = tfu.usable_cash(got)[0].value
    assert (row["value_unrounded"], str(cash)) == ("3019000000.000", "3019000000")
    assert Decimal(row["value_unrounded"]) == cash == Decimal(row["value"])


@pytest.mark.skipif(not (REAL.exists() and cli.HSY_REFERENCE_ZIP.exists()), reason="the SEC snapshots are local data")
def test_the_real_recounts_files_are_unchanged():
    entry, issuers = rebuild.universe(REAL)
    assert (len(issuers), sum(a.counted for a in issuers)) == (46, 23)
    assert all(len(a.zips) == 3 and len(a.filings) == 2 for a in issuers)
    assert entry["result"]["count_figures"]["counted"] == 23
