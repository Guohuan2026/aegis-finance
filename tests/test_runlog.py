"""The run log and the valuation gate (M3 increment 5, slice 5b; D-090)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from aegis import cli, runlog, runrecord
from aegis.model import assumptions
from aegis.model import freeze as fz
from tests import test_credit_metrics as tcm

ROOT = Path(__file__).resolve().parents[1]
NOV = date(2026, 11, 28)
WHEN = datetime(2026, 12, 8, 21, 0, tzinfo=UTC)
TABLE = "data/curated/debt_instruments.csv"
SETTINGS = {"method": "fcff", "terminal_growth": 0.02}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def base():
    return assumptions.load_toml(ROOT / "configs" / "assumptions" / "hsy_base.toml")


def make_run(tmp: Path, aset, repo: Path | None = None, **changes) -> tuple[Path, Path]:
    """A synthetic verified run made from `aset`, pinning a curated table under `repo` (default `tmp/repo`)."""
    repo = repo or tmp / "repo"
    (repo / "data" / "curated").mkdir(parents=True, exist_ok=True)
    if not (repo / TABLE).exists():
        (repo / TABLE).write_text("instrument,principal\nnote,500\n")
    root = tcm.publish(tmp / "out")
    folder = root / "runs" / tcm.RUN_ID
    (folder / runrecord.ASSUMPTIONS).write_text("key,period_index,value\nx,1,0.5\n")
    inputs = {"code": {"state": "clean", "commit": "a" * 40, "dirty_paths": []}, "snapshots": [], "history": [],
              "assumption_set_id": aset.set_id, "config": {p.name: sha(p) for p in runrecord.CONFIG},
              "tables": {"debt": {"path": TABLE, "sha256": sha(repo / TABLE)},
                         "assumptions": {"path": "configs/assumptions/hsy_base.toml", "sha256": "0" * 64}}}  # fmt: skip
    record = json.loads((folder / "model.run.json").read_text())
    side = {"file": runrecord.ASSUMPTIONS, "sha256": sha(folder / runrecord.ASSUMPTIONS)}
    record |= {"assumption_set_id": aset.set_id, "inputs": inputs, "input_manifest_sha256":
               runrecord.manifest_hash(inputs), "sidecars": {**record["sidecars"], "assumptions": side}}  # fmt: skip
    record |= changes
    (folder / "model.run.json").write_text(json.dumps(record))
    return folder, repo


@pytest.fixture
def setup(tmp_path, base):
    ledger, log = tmp_path / "frozen.csv", tmp_path / "out" / "run_log.jsonl"
    fz.freeze(base, "configs/assumptions/hsy_base.toml", "Claude", "test", ledger, now=WHEN)
    folder, repo = make_run(tmp_path, base)
    return {"aset": base, "folder": folder, "repo": repo, "ledger": ledger, "log": log}


def gate(s, **kw):
    kw = {"log": s["log"], "ledger": s["ledger"], "root": s["repo"], "now": WHEN, **kw}
    return runlog.valuation_gate(s["aset"], s["folder"], 47111, NOV, "value", SETTINGS, **kw)


def test_the_gate_logs_the_entry_before_it_returns(setup):
    t = gate(setup)
    (entry,) = runlog.read_log(setup["log"])  # the entry is on disk when the ticket exists
    assert entry["entry_id"] == t.entry_id and entry["event"] == "started" and entry["revision"] is False
    assert (t.run_id, t.approved_assumption_hash) == (tcm.RUN_ID, setup["aset"].set_id)
    assert entry["input_manifest_sha256"] == t.input_manifest_sha256 and entry["config"] == SETTINGS
    assert entry["frozen_at"] == "2026-12-08T21:00:00+00:00" and entry["config_hash"] == runlog.config_hash(SETTINGS)
    assert runlog.check_ticket(t, setup["log"]) == entry
    with pytest.raises(ValueError, match="a shown result must be recorded"):
        runlog.finish(t, "shown", log=setup["log"], now=WHEN)
    with pytest.raises(ValueError, match="and only a shown one"):
        runlog.finish(t, "failed", log=setup["log"], now=WHEN, result={"x": 1})
    runlog.finish(t, "shown", log=setup["log"], now=WHEN, result={"value": 1.5})
    with pytest.raises(ValueError, match="already finished"):
        runlog.check_ticket(t, setup["log"])
    with pytest.raises(ValueError, match="outcome must be one of"):
        runlog.finish(t, "great", log=setup["log"])


def _edit_inputs(record):
    record["inputs"]["tables"]["debt"]["sha256"] = "1" * 64  # the record no longer hashes to its manifest


@pytest.mark.parametrize(("change", "message"), [
    ({"publication": "unverified draft"}, "not a verified publication"),
    ({"validation": {"status": "failed"}}, "not a verified publication"),
    ({"status": "draft"}, "not from an approved set"),
    ({"draft": True}, "not from an approved set"),
    ({"assumption_set_id": "cd" * 32}, "used set cdcdcdcdcdcd, not the frozen set"),
    ({"cik": 1}, "for CIK 1"),
    ({"as_of": "2026-11-27"}, "as of 2026-11-27"),
    ({"input_manifest_sha256": "0" * 64}, "do not hash to the run's input_manifest_sha256"),
    ({"inputs": None}, "do not hash to the run's input_manifest_sha256"),
])  # fmt: skip
def test_a_run_that_does_not_qualify_is_refused_and_nothing_is_logged(tmp_path, base, change, message):
    ledger = tmp_path / "frozen.csv"
    fz.freeze(base, "f", "Claude", "test", ledger, now=WHEN)
    folder, repo = make_run(tmp_path, base, **change)
    s = {"aset": base, "folder": folder, "repo": repo, "ledger": ledger, "log": tmp_path / "log.jsonl"}
    with pytest.raises(ValueError, match=message):
        gate(s)
    assert not s["log"].exists()


def test_tampered_files_and_records_are_refused(setup):
    folder = setup["folder"]
    (folder / runrecord.ASSUMPTIONS).write_text("key,period_index,value\nx,1,0.6\n")
    with pytest.raises(ValueError, match="assumptions file does not match"):
        gate(setup)
    folder2, _ = make_run(setup["folder"].parents[2] / "again", setup["aset"])
    record = json.loads((folder2 / "model.run.json").read_text())
    _edit_inputs(record)
    (folder2 / "model.run.json").write_text(json.dumps(record))
    with pytest.raises(ValueError, match="do not hash"):
        gate({**setup, "folder": folder2})
    assert not setup["log"].exists()


def test_an_unfrozen_or_edited_set_is_refused(setup, base):
    first = base.assumptions[0]
    edited = dataclasses.replace(base, assumptions=(dataclasses.replace(first, values=tuple(v + 0.001 for v in
                                 first.values)), *base.assumptions[1:]))  # fmt: skip
    with pytest.raises(ValueError, match="is not frozen"):
        runlog.valuation_gate(edited, setup["folder"], 47111, NOV, "value", SETTINGS, log=setup["log"],
                              ledger=setup["ledger"], root=setup["repo"])  # fmt: skip
    with pytest.raises(ValueError, match="is not frozen"):
        gate({**setup, "ledger": setup["ledger"].with_name("empty.csv")})
    assert not setup["log"].exists()


def test_a_changed_input_needs_a_new_run_and_a_new_record(setup, base):
    t1 = gate(setup)
    (setup["repo"] / TABLE).write_text("instrument,principal\nnote,600\n")  # a curated table changes
    with pytest.raises(ValueError, match=f"curated table {TABLE} has changed since the run"):
        gate(setup)
    # A new run pins the new table: a new manifest hash, so the old entry does not cover it.
    folder2, _ = make_run(setup["folder"].parents[2] / "new", base, setup["repo"])
    new = {**setup, "folder": folder2}
    rec1 = json.loads((setup["folder"] / "model.run.json").read_text())
    rec2 = json.loads((folder2 / "model.run.json").read_text())
    assert rec2["input_manifest_sha256"] != rec1["input_manifest_sha256"]
    with pytest.raises(ValueError, match="a revision needs a stated reason"):
        gate(new)
    t2 = gate(new, revision_reason="debt table corrected (new filing)")
    entries = runlog.read_log(setup["log"])
    assert [e["entry_id"] for e in entries] == [t1.entry_id, t2.entry_id] and t2.entry_id != t1.entry_id
    assert entries[1]["revision"] is True and entries[1]["revision_reason"] == "debt table corrected (new filing)"
    with pytest.raises(ValueError, match="one line"):
        gate(new, revision_reason="two\nlines")


def test_the_manifest_hash_moves_with_every_kind_of_input():
    inputs = {"code": {"state": "clean", "commit": "a" * 40}, "snapshots": [{"sha256": "s", "path": "/x"}],
              "tables": {"debt": {"path": TABLE, "sha256": "t"}}, "assumption_set_id": "set", "history": [1.0],
              "config": {"concept_map.csv": "c"}}  # fmt: skip
    h = runrecord.manifest_hash(inputs)
    for change in ({"code": {"state": "clean", "commit": "b" * 40}}, {"assumption_set_id": "other"},
                   {"tables": {"debt": {"path": TABLE, "sha256": "u"}}}, {"history": [1.5]},
                   {"snapshots": [{"sha256": "r", "path": "/x"}]}, {"config": {"concept_map.csv": "d"}}):  # fmt: skip
        assert runrecord.manifest_hash({**inputs, **change}) != h
    assert runrecord.manifest_hash({**inputs, "snapshots": [{"sha256": "s", "path": "/elsewhere"}]}) == h  # local


def test_the_same_inputs_again_are_not_a_revision_but_other_settings_are(setup):
    t1, t2 = gate(setup), gate(setup)  # the same instant, the same inputs: still two entries
    entries = runlog.read_log(setup["log"])
    assert t1.entry_id != t2.entry_id and [(e["seq"], e["revision"]) for e in entries] == [(1, False), (2, False)]
    other = {**SETTINGS, "terminal_growth": 0.03}
    with pytest.raises(ValueError, match="revision needs a stated reason"):
        runlog.valuation_gate(setup["aset"], setup["folder"], 47111, NOV, "value", other, log=setup["log"],
                              ledger=setup["ledger"], root=setup["repo"])  # fmt: skip
    runlog.valuation_gate(setup["aset"], setup["folder"], 47111, NOV, "value", other, revision_reason="growth view",
                          log=setup["log"], ledger=setup["ledger"], root=setup["repo"])  # fmt: skip
    t3 = gate(setup)  # back to inputs already logged: on record, so not a revision
    assert runlog.check_ticket(t3, setup["log"])["revision"] is False
    # Another command or date is not a revision of this one.
    runlog.valuation_gate(setup["aset"], setup["folder"], 47111, NOV, "reverse-dcf", {"x": 1}, log=setup["log"],
                          ledger=setup["ledger"], root=setup["repo"])  # fmt: skip


def test_a_ticket_without_its_entry_is_refused(setup):
    t = gate(setup)
    with pytest.raises(ValueError, match="no run log entry"):
        runlog.check_ticket(dataclasses.replace(t, entry_id="f" * 64), setup["log"])
    with pytest.raises(ValueError, match="records other inputs"):
        runlog.check_ticket(dataclasses.replace(t, config_hash="0" * 64), setup["log"])
    with pytest.raises(ValueError, match="no run log entry"):
        runlog.check_ticket(t, setup["log"].with_name("other.jsonl"))


@pytest.mark.parametrize(("line", "message"), [("not json", "not JSON"), ("[1]", "not a run log entry"),
                                               ('{"event": "x"}', "not a run log entry"),
                                               ('{"event": "evidence", "entry_id": null}', "line 2 is not a run log")
                                               ])  # fmt: skip
def test_a_malformed_log_is_refused(setup, line, message):
    gate(setup)
    with open(setup["log"], "a") as fh:
        fh.write(line + "\n")
    with pytest.raises(ValueError, match=message):
        runlog.read_log(setup["log"])


def test_the_cli_prints_the_log(setup, capsys):
    t = gate(setup)
    runlog.finish(t, "shown", log=setup["log"], now=WHEN, result={"value": 1.5})
    assert cli.main(["runlog", "--log", str(setup["log"])]) == 0
    out = capsys.readouterr().out
    assert "1 valuation entries" in out and f"entry {t.entry_id[:12]}: shown 2026-12-08T21:00:00+00:00" in out
    assert f"result {runlog.config_hash({'value': 1.5})[:12]}" in out
    runlog.evidence("credit ltm", 47111, NOV, {}, {}, {"x": 1}, log=setup["log"], now=WHEN)
    assert cli.main(["runlog", "--log", str(setup["log"])]) == 0
    assert "1 evidence entries" in capsys.readouterr().out
    assert f"run {tcm.RUN_ID}" in out and f"set {setup['aset'].set_id[:12]} (frozen 2026-12-08T21:00:00+00:00)" in out
    assert cli.main(["runlog", "--log", str(setup["log"].with_name("none.jsonl"))]) == 0
    assert "0 valuation entries, 0 evidence entries" in capsys.readouterr().out
    setup["log"].write_text("oops\n")
    assert cli.main(["runlog", "--log", str(setup["log"])]) == cli.EXIT_QA_FAILED


def test_a_changed_concept_map_or_a_missing_table_is_refused(tmp_path, base, monkeypatch):
    copies = []
    for p in runrecord.CONFIG:
        c = tmp_path / p.name
        c.write_bytes(p.read_bytes())
        copies.append(c)
    monkeypatch.setattr(runrecord, "CONFIG", tuple(copies))
    ledger = tmp_path / "frozen.csv"
    fz.freeze(base, "f", "Claude", "test", ledger, now=WHEN)
    folder, repo = make_run(tmp_path, base)
    s = {"aset": base, "folder": folder, "repo": repo, "ledger": ledger, "log": tmp_path / "log.jsonl"}
    copies[0].write_text(copies[0].read_text() + "\n")
    with pytest.raises(ValueError, match=f"concept configuration {copies[0].name} has changed"):
        gate(s)
    copies[0].write_text(copies[0].read_text()[:-1])
    (repo / TABLE).unlink()
    with pytest.raises(ValueError, match=r"curated table .* has changed since the run"):
        gate(s)
    assert not s["log"].exists()


@dataclasses.dataclass(frozen=True)
class Inner:
    when: date
    amount: Decimal


@dataclasses.dataclass(frozen=True)
class Outer:
    name: str
    parts: tuple[Inner, ...]
    by_year: dict
    note: object = None


def test_plain_turns_results_into_exact_json_and_refuses_what_it_cannot_record():
    import numpy as np

    o = Outer("x", (Inner(date(2026, 9, 27), Decimal("1.10")),), {2027: 1.5, "a": np.float64(2.5)}, np.int64(3))
    assert runlog.plain(o) == {"name": "x", "parts": [{"when": "2026-09-27", "amount": "1.10"}],
                               "by_year": [[2027, 1.5], ["a", 2.5]], "note": 3}  # fmt: skip
    assert runlog.plain({"a": (1, None, True)}) == {"a": [1, None, True]}
    for bad, message in ((float("nan"), "finite"), (float("inf"), "finite"), (object(), "cannot record")):
        with pytest.raises(ValueError, match=message):
            runlog.plain({"x": [bad]})


def test_a_shown_result_is_recorded_with_its_hash_and_read_back(setup):
    t = gate(setup)
    runlog.finish(t, "shown", log=setup["log"], now=WHEN, result={"dcf": Inner(date(2026, 9, 27), Decimal("43002.3"))})
    _, finished = runlog.read_log(setup["log"])
    assert finished["result"] == {"dcf": {"when": "2026-09-27", "amount": "43002.3"}}
    assert finished["result_sha256"] == runlog.config_hash(finished["result"])
    assert runlog.result_of(t.entry_id[:12], setup["log"]) == finished
    for short, message in (("abc", "at least 12"), ("0" * 12, "no recorded result")):
        with pytest.raises(ValueError, match=message):
            runlog.result_of(short, setup["log"])
    lines = setup["log"].read_text().splitlines()
    setup["log"].write_text(lines[0] + "\n" + lines[1].replace("43002.3", "53002.3") + "\n")
    with pytest.raises(ValueError, match="no longer matches its hash"):
        runlog.result_of(t.entry_id, setup["log"])
    setup["log"].write_text(lines[0] + "\n" + lines[1] + "\n" + lines[1] + "\n")
    with pytest.raises(ValueError, match="ambiguous"):
        runlog.result_of(t.entry_id, setup["log"])


def test_a_failed_run_records_no_result(setup):
    t = gate(setup)
    runlog.finish(t, "failed", "boom", log=setup["log"], now=WHEN)
    assert "result" not in runlog.read_log(setup["log"])[-1]
    with pytest.raises(ValueError, match="no recorded result"):
        runlog.result_of(t.entry_id, setup["log"])


def test_an_evidence_entry_hashes_its_inputs_and_result(tmp_path):
    log, src = tmp_path / "log.jsonl", tmp_path / "table.csv"
    src.write_text("a,b\n1,2\n")
    eid = runlog.evidence("liquidity headroom", 47111, date(2026, 11, 28), {"table": src}, {"runs": ["hsy"]},
                          {"headroom": Decimal("12.25")}, log=log, now=WHEN)  # fmt: skip
    (e,) = runlog.read_log(log)
    assert e["event"] == "evidence" and e["entry_id"] == eid and e["seq"] == 1 and e["as_of"] == "2026-11-28"
    assert e["inputs"] == {"table": {"path": str(src), "sha256": hashlib.sha256(src.read_bytes()).hexdigest()}}
    assert e["result"] == {"headroom": "12.25"} and e["config"] == {"runs": ["hsy"]}
    assert e["recorded_at"] == WHEN.isoformat() and set(e["code"]) == {"state", "commit"}
    body = {k: v for k, v in e.items() if k != "entry_id"}
    assert eid == hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    assert runlog.result_of(eid, log) == e
    eid2 = runlog.evidence("liquidity headroom", 47111, date(2026, 11, 28), {"table": src}, {}, {"h": 1}, log=log,
                           now=WHEN)  # fmt: skip
    assert eid2 != eid and runlog.read_log(log)[-1]["seq"] == 2
    with pytest.raises(ValueError, match="is not a file"):
        runlog.evidence("x", 47111, date(2026, 11, 28), {"t": tmp_path / "none.csv"}, {}, {}, log=log)
    assert len(runlog.read_log(log)) == 2  # a refusal writes nothing


@pytest.mark.parametrize(("old", "new"), [
    ('"sha256": "', '"sha256": "0'),  # an input's hash
    ('"as_of": "2026-11-28"', '"as_of": "2026-11-27"'),
    ('"runs": ["hsy"]', '"runs": ["peer"]'),
    ('"commit": ', '"commit": "edited", "was": '),
])  # fmt: skip
def test_an_evidence_line_that_no_longer_matches_its_id_is_refused(tmp_path, old, new):
    """The result still matches its own hash; only the line's id shows the edit (Codex BAO1; D-237)."""
    log, src = tmp_path / "log.jsonl", tmp_path / "table.csv"
    src.write_text("a,b\n1,2\n")
    eid = runlog.evidence("liquidity headroom", 47111, date(2026, 11, 28), {"table": src}, {"runs": ["hsy"]},
                          {"headroom": Decimal("12.25")}, log=log, now=WHEN)  # fmt: skip
    text = log.read_text()
    assert text.count(old) == 1 and runlog.result_of(eid, log)
    log.write_text(text.replace(old, new))
    with pytest.raises(ValueError, match=f"{eid[:12]}: the line no longer matches its id"):
        runlog.result_of(eid, log)


def whole_log(setup) -> list[str]:
    """A log with a started, a finished and two evidence lines."""
    log, src = setup["log"], setup["log"].parent.parent / "table.csv"
    src.write_text("a,b\n1,2\n")
    runlog.finish(gate(setup), "shown", log=log, now=WHEN, result={"dcf": 1})
    for n in (1, 2):
        runlog.evidence("treasury table", 47111, date(2026, 11, 28), {"table": src}, {}, {"n": n}, log=log, now=WHEN)
    return log.read_text().splitlines()


def test_every_line_of_a_log_is_checked(setup):
    lines = whole_log(setup)
    assert [e["event"] for e in runlog.verified(setup["log"])] == ["started", "finished", "evidence", "evidence"]
    assert runlog.verified(setup["log"].with_name("none.jsonl")) == ()
    edited = lambda n, old, new: [x.replace(old, new) if i == n else x for i, x in enumerate(lines)]  # noqa: E731
    for changed, said in (
        (edited(0, '"command": "value"', '"command": "other"'), "line 1 is not as it was logged"),
        (edited(2, '"command": "treasury table"', '"command": "treasury check"'), "the line no longer matches its id"),
        (edited(2, '"event": "evidence"', '"event": "started"'), "line 3 is not as it was logged"),
        (edited(2, '"event": "evidence"', '"event": "finished"'), "line 3 is not as it was logged"),
        (edited(1, '{"dcf": 1}', '{"dcf": 2}'), "the result no longer matches its hash"),
        (lines[1:], "line 1 is not as it was logged"),  # a finished line without its started one
        ([*lines[:2], lines[3]], "or a line before it is missing"),
        ([lines[2], *lines[:2], lines[3]], "line 1 is not as it was logged"),  # another order
    ):
        assert changed != lines
        setup["log"].write_text("\n".join(changed) + "\n")
        with pytest.raises(ValueError, match=said):
            runlog.verified(setup["log"])


def test_an_entry_read_as_evidence_is_an_evidence_line(setup):
    """A finished line's id is its started line's, so nothing else on it is covered by a hash (Codex BAP1)."""
    whole_log(setup)
    _, finished, evidence, _ = runlog.read_log(setup["log"])
    assert runlog.evidence_of(evidence["entry_id"], setup["log"]) == evidence
    assert runlog.result_of(finished["entry_id"], setup["log"]) == finished
    with pytest.raises(ValueError, match="is not an evidence line"):
        runlog.evidence_of(finished["entry_id"], setup["log"])


@pytest.mark.skipif(not Path("outputs/run_log.jsonl").exists(), reason="the run log is local data")
def test_every_line_of_the_real_log_is_as_it_was_logged():
    assert len(runlog.verified()) >= 57


@dataclasses.dataclass(frozen=True)
class WithProperty:
    a: int

    @property
    def doubled(self) -> int:
        return self.a * 2

    @property
    def _hidden(self) -> int:
        return 0


def test_plain_records_public_properties_beside_fields():
    assert runlog.plain(WithProperty(3)) == {"a": 3, "doubled": 6}  # D-119: a first gap or tightest window
    assert runlog.computed(WithProperty) == ("doubled",)


def test_a_result_on_a_line_that_is_not_a_shown_finish_is_never_quoted(setup):
    """finish() refuses to record a result for a failed run; the readers refuse one too, even with a valid hash, so an
    edited line cannot be quoted (Codex BAB1; D-219)."""
    from aegis.deliver import core

    t = gate(setup)
    runlog.finish(t, "shown", log=setup["log"], now=WHEN, result={"x": 1})
    assert runlog.result_of(t.entry_id, setup["log"])["outcome"] == "shown"
    lines = setup["log"].read_text().splitlines()
    finished = json.loads(lines[-1])
    finished["outcome"] = "failed"
    setup["log"].write_text("\n".join([*lines[:-1], json.dumps(finished)]) + "\n")
    assert runlog.result_hash(finished["result"]) == finished["result_sha256"]  # the hash alone would pass
    with pytest.raises(ValueError, match="neither evidence nor a shown finish"):
        runlog.result_of(t.entry_id, setup["log"])
    head = runlog.read_log(setup["log"])[0]
    assert head["command"] not in core.sources(setup["log"], head["cik"], head["as_of"], allow_dirty=True)


def test_a_line_is_added_whole_or_not_at_all(tmp_path, monkeypatch):
    """Codex BAF4: a failed or interrupted append leaves the log as it was; an unfinished line is never built on."""
    log = tmp_path / "log.jsonl"
    runlog._append(log, {"event": runlog.EVIDENCE, "n": 1})
    runlog._append(log, {"event": runlog.EVIDENCE, "n": 2})
    before = log.read_bytes()
    assert [e["n"] for e in runlog.read_log(log)] == [1, 2]

    def interrupted(*a):
        raise OSError("disk full")

    for name in ("fsync", "replace"):
        with monkeypatch.context() as m:
            m.setattr(runlog.os, name, interrupted)
            with pytest.raises(OSError, match="disk full"):
                runlog._append(log, {"event": runlog.EVIDENCE, "n": 3})
        assert log.read_bytes() == before
    runlog._append(log, {"event": runlog.EVIDENCE, "n": 4})
    assert log.read_bytes().startswith(before) and [e["n"] for e in runlog.read_log(log)] == [1, 2, 4]
    (tmp_path / "alias").symlink_to(log)
    runlog._append(tmp_path / "alias", {"event": runlog.EVIDENCE, "n": 6})
    assert (tmp_path / "alias").is_symlink() and runlog.read_log(log)[-1]["n"] == 6
    log.write_bytes(before[:-1])
    with pytest.raises(ValueError, match="unfinished line"):
        runlog._append(log, {"event": runlog.EVIDENCE, "n": 5})


def test_appends_from_several_threads_lose_nothing(tmp_path):
    log = tmp_path / "log.jsonl"
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda n: runlog._append(log, {"event": runlog.EVIDENCE, "n": n}), range(40)))
    assert sorted(e["n"] for e in runlog.read_log(log)) == list(range(40))


@pytest.mark.parametrize(("changed_at", "logged"), [(None, True), (0, False), (1, False)])
def test_evidence_is_refused_when_the_checkout_changed_since_the_run_began(tmp_path, monkeypatch, changed_at, logged):
    """Checked with the commit it records, and again just before the line is added (Codex BAF4)."""
    began = {"state": "clean", "commit": "a" * 40, "dirty_paths": []}
    states = [began | {"commit": "b" * 40} if k == changed_at else began for k in range(2)]
    calls = iter(states)
    monkeypatch.setattr(runrecord, "code_version", lambda *a: next(calls))
    log = tmp_path / "log.jsonl"
    try:
        runlog.evidence("x", 1, date(2026, 11, 28), {}, {}, {"n": 1}, log=log, started_from=began)
    except ValueError as exc:
        assert "changed during the run" in str(exc) and not logged
    assert log.exists() == logged
