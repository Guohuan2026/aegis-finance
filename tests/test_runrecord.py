"""Run records (M2 increment 7a, D-053; Codex X2-X4, X8): the inputs a run pins, its input hash, the engine's values
beside the workbook, the unverified-draft rule and the run index, on the committed Hershey fixture."""

import csv
import json
import shutil
import subprocess

import duckdb
import pytest
from openpyxl import load_workbook
from test_model_hsy import hsy, model_nov  # noqa: F401  (fixtures)
from test_workbook_command import FILES, FIXTURE, command, current, inputs_value, listing, sha256, store  # noqa: F401

from aegis import cli, runrecord

REAL_CODE_VERSION = runrecord.code_version  # before the clean-checkout fixture replaces it
DIRTY = {"state": "dirty", "commit": "1" * 40, "dirty_paths": ["src/aegis/cli.py"]}


def publish(tmp_path, monkeypatch, store, *extra, as_of="2026-11-28", out="outputs/hsy"):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    assert cli.main(command(store, "--out", out, *extra, as_of=as_of)) == 0
    pointer, run = current(tmp_path / out)
    return pointer, run, json.loads((run / cli.RUN_RECORD).read_text())


def read(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def test_the_code_version_comes_from_git(tmp_path, monkeypatch):
    real = REAL_CODE_VERSION()  # this checkout, read-only
    assert real["state"] in ("clean", "dirty") and len(real["commit"]) == 40
    assert REAL_CODE_VERSION(tmp_path)["state"] == "unknown"  # not a checkout
    answers = {("rev-parse", "--show-toplevel"): str(tmp_path) + "\n", ("rev-parse", "HEAD"): "a" * 40 + "\n"}

    def git(status):
        return lambda root, *args: answers.get(args, status)

    monkeypatch.setattr(runrecord, "_git", git(""))
    assert REAL_CODE_VERSION(tmp_path) == {"state": "clean", "commit": "a" * 40, "dirty_paths": []}
    monkeypatch.setattr(runrecord, "_git", git(" M src/aegis/cli.py\n?? notes.py\n"))
    assert REAL_CODE_VERSION(tmp_path) == {"state": "dirty", "commit": "a" * 40,
                                           "dirty_paths": ["notes.py", "src/aegis/cli.py"]}  # fmt: skip
    assert REAL_CODE_VERSION(tmp_path / "sub")["state"] == "unknown"  # inside a checkout, not its root

    def broken(root, *args):
        raise subprocess.CalledProcessError(128, "git")

    monkeypatch.setattr(runrecord, "_git", broken)
    assert REAL_CODE_VERSION(tmp_path)["state"] == "unknown"
    assert [runrecord.publication({"state": s}) for s in ("clean", "dirty", "unknown")] == [
        runrecord.VERIFIED, runrecord.UNVERIFIED, runrecord.UNVERIFIED]  # fmt: skip


@pytest.mark.parametrize("state", ["dirty", "unknown"])
def test_uncommitted_code_is_refused_unless_allowed_then_labelled(tmp_path, monkeypatch, capsys, store, state):  # noqa: F811
    # Codex X3: a verified run comes from a clean checkout; --allow-dirty publishes an unverified draft, said so in
    # the run record, the pointer and the workbook.
    code = dict(DIRTY, state=state) if state == "dirty" else {"state": "unknown", "commit": None, "dirty_paths": []}
    monkeypatch.setattr(runrecord, "code_version", lambda root=None: code)
    monkeypatch.chdir(tmp_path)
    assert cli.main(command(store, "--out", "out")) == 1
    assert f"the code is {state}" in capsys.readouterr().err and not (tmp_path / "out").exists()
    pointer, run, record = publish(tmp_path, monkeypatch, store, "--allow-dirty", out="out")
    assert record["publication"] == pointer["publication"] == runrecord.UNVERIFIED
    assert record["inputs"]["code"] == code
    cell = inputs_value(load_workbook(run / cli.WORKBOOK), "publication")
    assert cell.value == runrecord.UNVERIFIED and cell.fill.start_color.rgb.endswith("FFC7CE")  # red
    assert f"publication: unverified draft (code {state}" in capsys.readouterr().out


def test_the_record_pins_every_history_value_to_its_source(tmp_path, monkeypatch, store, model_nov):  # noqa: F811
    # J1, Codex X3: each value the model read, with the fact (and the raw snapshot behind it), override or derivation
    # it came from; the concept map, packages and code revision.
    hist = model_nov[0]
    pointer, _, record = publish(tmp_path, monkeypatch, store)
    inputs = record["inputs"]
    assert (record["record_version"], record["publication"], pointer["publication"]) == (3, "verified", "verified")
    assert inputs["code"] == {"state": "clean", "commit": "0" * 40, "dirty_paths": []}
    assert set(inputs["packages"]) == {"python", *runrecord.PACKAGES}
    pinned = {(h["line"], h["fiscal_year"]): h for h in inputs["history"]}
    assert len(pinned) == len(inputs["history"]) == len(hist.values)
    assert all(pinned[k]["value"] == v for k, v in hist.values.items())
    kinds = {k: [h for h in inputs["history"] if h["source"] == k] for k in ("fact", "override", "derived")}
    assert all(kinds.values()) and sum(map(len, kinds.values())) == len(hist.values)
    assert all(h["fact_id"] and h["snapshot_id"] and h["accession"] for h in kinds["fact"])
    assert {h["override_id"] for h in kinds["override"]} == {o["override_id"] for o in inputs["overrides"]}
    assert all(o["citation"] for o in inputs["overrides"])
    assert [s["snapshot_id"] for s in inputs["snapshots"]] == [sha256(FIXTURE)]  # the raw bytes' own hash
    assert inputs["config"] == {p.name: sha256(p) for p in runrecord.CONFIG}
    assert inputs["fingerprints"]["history"] == hist.fingerprint()
    assert inputs["engine_input_hash"] == record["input_hash"] and inputs["db"] == str(store)


def test_the_input_hash_ignores_paths_and_time_but_not_inputs(tmp_path, monkeypatch, store):  # noqa: F811
    # Codex X4: the same inputs from another folder, another copy of the store and another time give the same hash
    # and a different run id; a different date or code revision does not.
    _, _, first = publish(tmp_path, monkeypatch, store)
    moved = tmp_path / "elsewhere" / "copy.duckdb"
    moved.parent.mkdir()
    shutil.copyfile(store, moved)
    _, _, second = publish(tmp_path, monkeypatch, moved, out="other/hsy")
    assert second["input_manifest_sha256"] == first["input_manifest_sha256"]
    assert second["run_id"] != first["run_id"] and second["inputs"]["db"] != first["inputs"]["db"]
    _, _, earlier = publish(tmp_path, monkeypatch, store, as_of="2026-02-18", out="feb/hsy")
    assert earlier["input_manifest_sha256"] != first["input_manifest_sha256"]
    monkeypatch.setattr(runrecord, "code_version", lambda root=None: dict(DIRTY, state="clean", dirty_paths=[]))
    _, _, recoded = publish(tmp_path, monkeypatch, store, out="code/hsy")
    assert recoded["input_manifest_sha256"] != first["input_manifest_sha256"]
    assert runrecord.manifest_hash(first["inputs"]) == first["input_manifest_sha256"]  # recomputable from the record


def test_the_sidecars_hold_the_engine_values_at_full_precision(tmp_path, monkeypatch, store, model_nov):  # noqa: F811
    _, aset, _, model, _ = model_nov
    _, run, record = publish(tmp_path, monkeypatch, store)
    rows = read(run / runrecord.FORECAST)
    frames = {"IS": model.income_statement, "BS": model.balance_sheet, "CF": model.cash_flow, "VALVE": model.valve}
    got = {(r["group"], r["line"], int(r["fiscal_year"])): r["value"] for r in rows}
    assert len(got) == len(rows)  # one row per group, line and year
    for group, frame in frames.items():
        for line in frame.index:
            for year in frame.columns:
                value = frame.at[line, year]
                text = got.pop((group, str(line), int(year)))
                assert (text == "") if value != value else float(text) == value  # exactly, not within a tolerance
    assert len(got) == len(model.debt) * len(runrecord.DEBT_FIELDS)
    assert all(float(got[("DEBT", f"{r.instrument_id}.closing", r.fiscal_year)]) == r.closing
               for r in model.debt.itertuples())  # fmt: skip
    assumed = read(run / runrecord.ASSUMPTIONS)
    assert [(r["key"], int(r["period_index"]), float(r["value"])) for r in assumed] == [
        (a.key, i, v) for a in aset.assumptions for i, v in enumerate(a.values)]  # fmt: skip
    for name, file in (("forecast", runrecord.FORECAST), ("assumptions", runrecord.ASSUMPTIONS)):
        assert record["sidecars"][name]["sha256"] == sha256(run / file)
    assert sorted(p.name for p in run.iterdir()) == sorted(FILES)


def index_rows(path):
    con = duckdb.connect(str(path), read_only=True)
    try:
        return {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in ("model_run", "assumption_set", "assumption", "forecast_line")}  # fmt: skip
    finally:
        con.close()


def test_the_index_is_rebuilt_from_the_run_folders(tmp_path, monkeypatch, capsys, store, model_nov):  # noqa: F811
    # Codex X2: the folders are the record; the index is derived, rebuilt whole, and never the M1 store.
    _, _, record = publish(tmp_path, monkeypatch, store)
    _, _, other = publish(tmp_path, monkeypatch, store, as_of="2026-02-18")
    old = tmp_path / "outputs/hsy/runs/old"  # a run recorded before format 2 (increment 5d)
    old.mkdir()
    (old / cli.RUN_RECORD).write_text(json.dumps({"run_id": "old"}))
    target = tmp_path / "index.duckdb"
    assert cli.main(["runs", "--outputs", "outputs", "--index", str(target)]) == 0
    printed = capsys.readouterr().out
    assert (
        "2 runs, 2 assumption sets" in printed and "skipped (recorded before format 2): outputs/hsy/runs/old" in printed
    )
    lines = record["sidecars"]["forecast"]["rows"] + other["sidecars"]["forecast"]["rows"]
    assumptions = record["sidecars"]["assumptions"]["rows"] + other["sidecars"]["assumptions"]["rows"]
    want = {"model_run": 2, "assumption_set": 2, "assumption": assumptions, "forecast_line": lines}
    assert index_rows(target) == want
    model = model_nov[3]
    con = duckdb.connect(str(target), read_only=True)
    cash = con.execute('SELECT value FROM forecast_line WHERE run_id = ? AND "group" = \'BS\' AND line = \'cash\' '
                       "AND fiscal_year = ?", [record["run_id"], model.years[-1]]).fetchone()[0]  # fmt: skip
    state = con.execute("SELECT publication, code_commit, input_manifest_sha256 FROM model_run WHERE run_id = ?",
                        [record["run_id"]]).fetchone()  # fmt: skip
    con.close()
    assert cash == model.balance_sheet.at["cash", model.years[-1]]
    assert state == ("verified", "0" * 40, record["input_manifest_sha256"])
    assert cli.main(["runs", "--outputs", "outputs", "--index", str(target)]) == 0  # rebuilt, same rows
    assert index_rows(target) == want


def test_the_index_refuses_tampered_runs_and_other_databases(tmp_path, monkeypatch, capsys, store):  # noqa: F811
    _, run, _ = publish(tmp_path, monkeypatch, store)
    target = tmp_path / "index.duckdb"
    assert cli.main(["runs", "--outputs", "outputs", "--index", str(target)]) == 0
    before, kept = sha256(target), sha256(store)
    with open(run / runrecord.FORECAST, "a") as fh:
        fh.write("IS,revenue,2099,1.0\n")
    assert cli.main(["runs", "--outputs", "outputs", "--index", str(target)]) == 2
    assert "model.forecast.csv: SHA-256 differs; the index is unchanged" in capsys.readouterr().err
    assert sha256(target) == before
    assert cli.main(["runs", "--outputs", "outputs", "--index", str(store)]) == 2
    assert "not a run index" in capsys.readouterr().err and sha256(store) == kept


def test_the_model_command_publishes_nothing(tmp_path, monkeypatch, capsys, store):  # noqa: F811
    # Codex X8: `aegis model` stays print-only and read-only.
    monkeypatch.chdir(tmp_path)
    kept = sha256(store)
    assert command(store)[-2] == "--ingest-config"  # `aegis model` takes no ticker plan
    assert cli.main(["model", *command(store)[1:-2]]) == 0
    assert "income statement" in capsys.readouterr().out.lower()
    assert listing(tmp_path) == {} and sha256(store) == kept
