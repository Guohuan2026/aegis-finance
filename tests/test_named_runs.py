"""A named kept run read by the credit and liquidity tools (M3 increment 4, slice 4b-i; D-082)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from aegis import cli
from aegis.credit import metrics as cm
from aegis.store import db
from aegis.treasury import liquidity as lq
from tests import test_credit_metrics as tcm
from tests import test_treasury_liquidity as tlq
from tests.test_treasury_coverage import with_pretax

NOV = date(2026, 11, 28)
NOTE = " (downside set, validation failed; review evidence, not validated)"
DOWNSIDE = {"scenario": "downside", "validation": {"status": "failed"}, "reconciliation": {"status": "passed"}}


def kept(root: Path, run_id: str, /, **changes) -> Path:
    """Turn a synthetic published run into a kept one: edit its record and drop current.json, as `_publish` does for
    a run whose validation failed (D-060)."""
    record_path = root / "runs" / run_id / "model.run.json"
    record = json.loads(record_path.read_text())
    record.update(changes)
    record_path.write_text(json.dumps(record))
    (root / "current.json").unlink()
    return root / "runs" / run_id


def test_a_failed_downside_run_is_read_by_name_and_labelled(tmp_path):
    folder = kept(tcm.publish(tmp_path), tcm.RUN_ID, **DOWNSIDE)
    b = cm.resolve_named_run(folder, 47111, NOV)
    assert (b.scenario, b.validation, b.review_evidence) == ("downside", "failed", True)
    assert b.basis == f"modelled, run {tcm.RUN_ID}{NOTE}"
    assert {m.basis for m in cm.forecast_metrics(b, cm.read_policy(tcm.POLICY))} == {b.basis}


def test_the_verified_base_run_reads_the_same_by_name_or_by_pointer(tmp_path):
    root = tcm.publish(tmp_path)
    by_pointer = cm.resolve_run(root, 47111, NOV)
    by_name = cm.resolve_named_run(root / "runs" / tcm.RUN_ID, 47111, NOV)
    assert by_name == by_pointer and by_name.scenario_note == "" and by_name.basis == f"modelled, run {tcm.RUN_ID}"
    # A passing set other than base still says which set it is.
    bull = cm.RunBundle("r", "h", NOV, root, {}, "bull", "passed")
    assert bull.basis == "modelled, run r (bull set, validation passed)"


def test_the_pointer_still_refuses_a_kept_downside_run(tmp_path):
    root = tcm.publish(tmp_path, **DOWNSIDE)
    with pytest.raises(ValueError, match="not the approved base set"):
        cm.resolve_run(root, 47111, NOV)


@pytest.mark.parametrize(("changes", "message"), [
    ({"status": "draft"}, "assumption set is not approved"),
    ({"draft": True}, "assumption set is not approved"),
    ({"publication": "unverified draft"}, "not a verified publication"),
    ({"validation": {}}, "no validation result"),
    ({"validation": {"status": "not run"}}, "no validation result"),
    ({"reconciliation": {"status": "failed"}}, "reconciliation failed"),
    ({"as_of": "2026-11-27"}, "as of 2026-11-27"),
    ({"cik": 1}, "for CIK 1"),
    ({"run_id": "20261202T000000.000000Z-cdcdcdcdcdcd"}, "folder and record name different runs"),
    ({"input_hash": "cd" * 32}, "does not name its input hash"),
    ({"sidecars": {"forecast": {"file": "model.forecast.csv", "sha256": "0" * 64}}}, "does not match"),
])  # fmt: skip
def test_a_named_run_that_does_not_qualify_is_refused(tmp_path, changes, message):
    folder = kept(tcm.publish(tmp_path), tcm.RUN_ID, **{**DOWNSIDE, **changes})
    with pytest.raises(ValueError, match=message):
        cm.resolve_named_run(folder, 47111, NOV)


def test_the_schedule_takes_a_named_run_and_keeps_its_label(tmp_path):
    con = tlq.load_hsy(db.connect())
    try:
        folder = kept(tlq.publish(tmp_path), tlq.RUN_ID, **DOWNSIDE)
        s = lq.schedule(con, 47111, NOV, cm.resolve_named_run(folder, 47111, NOV), tlq.TABLE, tlq.INSTRUMENTS)
        assert s.label == f"modelled, quarterly allocation of run {tlq.RUN_ID}{NOTE}" and s.passed
        base = lq.schedule(con, 47111, NOV, tlq.publish(tmp_path / "base"), tlq.TABLE, tlq.INSTRUMENTS)
        assert base.label == f"modelled, quarterly allocation of run {tlq.RUN_ID}"
        assert [q.cash_end for q in s.quarters] == [q.cash_end for q in base.quarters]  # same numbers, new label
        other = cm.resolve_named_run(folder, 47111, NOV)
        with pytest.raises(ValueError, match="not the cutoff 2026-11-27"):
            lq.schedule(con, 47111, date(2026, 11, 27), other, tlq.TABLE, tlq.INSTRUMENTS)
    finally:
        con.close()


@pytest.fixture
def store(tmp_path) -> Path:
    path = tmp_path / "store.duckdb"
    tlq.load_hsy(db.connect(path)).close()
    return path


def test_the_liquidity_commands_print_the_named_runs_label(store, tmp_path, capsys):
    folder = kept(with_pretax(tlq.publish(tmp_path / "out")), tlq.RUN_ID, **DOWNSIDE)
    common = ["--db", str(store), "--cik", "47111", "--as-of", "2026-11-28", "--run", str(folder), "--table",
              str(tlq.TABLE), "--instruments", tlq.INSTRUMENTS]  # fmt: skip
    assert cli.main(["liquidity", "quarterly", *common]) == 0
    head = f"Quarterly liquidity for CIK 47111 at 2026-11-28: modelled, quarterly allocation of run {tlq.RUN_ID}"
    assert head + NOTE in capsys.readouterr().out
    assert cli.main(["liquidity", "covenant", *common]) == 0
    out = capsys.readouterr().out
    assert f"quarterly allocation of run {tlq.RUN_ID}{NOTE}" in out and "Tightest window: " in out


def test_a_named_run_and_a_run_root_are_exclusive(store, tmp_path, capsys):
    folder = kept(tlq.publish(tmp_path / "out"), tlq.RUN_ID, **DOWNSIDE)
    with pytest.raises(SystemExit) as exc:
        cli.main(["liquidity", "quarterly", "--db", str(store), "--cik", "47111", "--as-of", "2026-11-28", "--run",
                  str(folder), "--run-root", str(tmp_path / "out")])  # fmt: skip
    assert exc.value.code == 2 and "not allowed with argument" in capsys.readouterr().err


def test_a_refused_named_run_is_an_error_not_a_dropped_forecast(store, tmp_path, capsys):
    folder = kept(tcm.publish(tmp_path / "out"), tcm.RUN_ID, **{**DOWNSIDE, "status": "draft"})
    args = ["--db", str(store), "--cik", "47111", "--as-of", "2026-11-28", "--windows", str(tcm.WINDOWS), "--run",
            str(folder)]  # fmt: skip
    for command in ("metrics", "cfads"):
        assert cli.main(["credit", command, *args]) == cli.EXIT_NOT_FOUND
        assert "no forecast: " in capsys.readouterr().err
    good = kept(tcm.publish(tmp_path / "good"), tcm.RUN_ID, **DOWNSIDE)
    assert cli.main(["credit", "metrics", *args[:-1], str(good)]) == 0
    assert f"FY2026-FY2026: modelled, run {tcm.RUN_ID}{NOTE}" in capsys.readouterr().out
