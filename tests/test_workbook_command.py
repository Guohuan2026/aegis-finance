"""`aegis workbook` (M2 increment 5d, D-049): the model as a live-formula workbook, its formula manifest and run
record, published together as one run behind a current-run pointer (Codex T1-T6), on the committed Hershey
fixture."""

import csv
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_model_hsy as fx
from openpyxl import load_workbook
from test_export_excel import flags, reconcile_all, reconcile_bridge, sheet_rows
from test_model_hsy import hsy, model_nov  # noqa: F401  (fixtures)

from aegis import cli, runrecord
from aegis.export import excel
from aegis.store import db

BUYBACKS, CONTRIBUTIONS, DEBT, EVENTS, WINDOWS = (fx.BUYBACKS, fx.CONTRIBUTIONS, fx.DEBT, fx.EVENTS, fx.WINDOWS)
FIXTURE, HSY, OVERRIDES, SUBMISSIONS = fx.FIXTURE, fx.HSY, fx.OVERRIDES, fx.SUBMISSIONS
FILES = (cli.WORKBOOK, cli.MANIFEST, cli.RUN_RECORD, runrecord.FORECAST, runrecord.ASSUMPTIONS)
PLAN = fx.ROOT / "configs/ingest.toml"


@pytest.fixture(scope="module")
def store(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("store") / "hsy.duckdb"
    con = db.connect(path)
    db.load_companyfacts(con, FIXTURE)
    db.load_submissions(con, SUBMISSIONS)
    db.load_overrides(con, OVERRIDES)
    con.close()
    return path


def command(store: Path, *extra: str, as_of: str = "2026-11-28") -> list[str]:
    tables = {"--debt": DEBT, "--buybacks": BUYBACKS, "--events": EVENTS, "--contributions": CONTRIBUTIONS,
              "--windows": WINDOWS, "--ingest-config": PLAN}  # fmt: skip
    return ["workbook", "--db", str(store), "--cik", str(HSY), "--as-of", as_of,
            *[x for k, v in tables.items() for x in (k, str(v))], *extra]  # fmt: skip


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def current(out: Path) -> tuple[dict, Path]:
    pointer = json.loads((out / cli.CURRENT).read_text())
    return pointer, out / pointer["run"]


def listing(out: Path) -> dict[str, str]:
    """Every file under the output folder with its sha256: what a refused or interrupted run must not change."""
    return {str(p.relative_to(out)): sha256(p) for p in sorted(out.rglob("*")) if p.is_file()}


def inputs_value(wb, name: str):
    ws = wb["Inputs"]
    return next(ws.cell(r, 2) for r in range(1, 30) if ws.cell(r, 1).value == name)


def test_the_command_publishes_one_linked_run_and_points_to_it(tmp_path, monkeypatch, capsys, store, model_nov):  # noqa: F811
    # Codex T1-T3, T5, T6: the default folder from the ticker; the three files share one run id; the manifest is
    # the workbook's formula cells; the workbook reconciles with the engine; a second run moves the pointer and has
    # the same content hash.
    _, aset, debt, model, auth = model_nov
    monkeypatch.chdir(tmp_path)
    assert cli.main(command(store)) == 0
    out = tmp_path / "outputs/hsy"
    pointer, run = current(out)
    printed = capsys.readouterr().out
    assert "DRAFT: not approved under H5" in printed and "pending judgments (placeholders)" in printed
    assert "validation: passed: engine checks 95/95, D-006 benchmark 6/6" in printed
    assert f"current run: outputs/hsy/{cli.CURRENT} -> runs/{pointer['run_id']}" in printed
    run_id = pointer["run_id"]
    assert run.name == run_id and run_id.endswith(model.input_hash[:12])
    assert sorted(p.name for p in run.iterdir()) == sorted(FILES)
    record = json.loads((run / cli.RUN_RECORD).read_text())
    wb = load_workbook(run / cli.WORKBOOK)
    with open(run / cli.MANIFEST, newline="") as fh:
        rows = list(csv.DictReader(fh))
    # One run id in all three, and the pointer's file hash is the file's.
    assert {r["run_id"] for r in rows} == {run_id} == {record["run_id"], inputs_value(wb, excel.RUN_ID).value}
    assert pointer["workbook_sha256"] == record["workbook"]["sha256"] == sha256(run / cli.WORKBOOK)
    assert record["manifest"]["sha256"] == sha256(run / cli.MANIFEST)
    # The manifest: the Manifest sheet's rows, and exactly the workbook's formula cells.
    sheet = [[str(c.value) if c.value is not None else "" for c in row] for row in wb["Manifest"].iter_rows(min_row=2)]
    assert [[r["sheet"], r["cell"], r["line"], r["fiscal_year"]] for r in rows] == sheet
    formulas = {(ws.title, c.coordinate) for ws in wb.worksheets for row in ws.iter_rows() for c in row
                if isinstance(c.value, str) and c.value.startswith("=")}  # fmt: skip
    assert {(r["sheet"], r["cell"]) for r in rows} == formulas and len(rows) == record["workbook"]["formula_cells"]
    # The run record: the engine run's identity, the draft label, the validation, the inputs read.
    assert record["input_hash"] == model.input_hash and record["assumption_set_id"] == aset.set_id
    assert (record["draft"], record["status"], record["workbook_slice"]) == (True, "draft", excel.SLICE)
    assert record["validation"]["status"] == "passed" and record["validation"]["checks"]["total"] == 95
    assert record["workbook"]["content_sha256"] == excel.content_hash(run / cli.WORKBOOK)
    assert record["inputs"]["tables"]["buybacks"]["sha256"] == sha256(BUYBACKS)
    assert record["command"][:2] == ["aegis", "workbook"]
    assert inputs_value(wb, "validation").value.startswith("passed: engine checks 95/95")
    # The published workbook is the model, line by line, with no flag.
    built = SimpleNamespace(manifest=tuple(excel.FormulaCell(r["sheet"], r["cell"], r["line"],
                                                             int(r["fiscal_year"]) if r["fiscal_year"] else None)
                                           for r in rows))  # fmt: skip
    reconcile_all(built, wb, model, debt)
    reconcile_bridge(wb, model, auth)
    assert set(flags(built, wb).values()) == {0.0}
    # A second run: a new folder, the pointer moved, the first run untouched, the same content.
    first = listing(run)
    assert cli.main(command(store)) == 0
    _, run2 = current(out)
    assert run2 != run and listing(run) == first
    second = json.loads((run2 / cli.RUN_RECORD).read_text())
    assert second["workbook"]["content_sha256"] == record["workbook"]["content_sha256"]
    assert second["input_hash"] == record["input_hash"] and second["run_id"] != run_id


def test_the_content_hash_leaves_out_the_run_id_and_nothing_else(tmp_path, model_nov):  # noqa: F811
    history, aset, debt, _, auth = model_nov
    paths = []
    for name in ("a", "b"):
        excel.build_workbook(history, aset, debt, tmp_path / f"{name}.xlsx", authorization=auth, run_id=name)
        paths.append(tmp_path / f"{name}.xlsx")
    assert excel.content_hash(paths[0]) == excel.content_hash(paths[1])
    wb = load_workbook(paths[1])
    rows = sheet_rows(wb, "Bridge")
    wb["Bridge"][f"D{rows['program']}"] = "=0"  # one formula changed
    wb.save(tmp_path / "c.xlsx")
    assert excel.content_hash(tmp_path / "c.xlsx") != excel.content_hash(paths[0])


def test_a_refused_set_or_a_missing_ticker_writes_nothing(tmp_path, monkeypatch, capsys, store):
    out = tmp_path / "out"
    assert cli.main(command(store, "--out", str(out))) == 0
    before = listing(out)
    capsys.readouterr()
    # Before the FY2025 10-K the base is FY2024, with no cited authorization: refused, as `aegis model` refuses it.
    assert cli.main(command(store, "--out", str(out), as_of="2026-02-17")) == 1
    assert "no cited remaining repurchase authorization at 2024-12-31" in capsys.readouterr().err
    assert listing(out) == before
    # No ticker for the CIK in the plan, and no --out.
    monkeypatch.chdir(tmp_path)
    args = command(store)
    args[args.index("--ingest-config") + 1] = str(tmp_path / "missing.toml")
    assert cli.main(args) == 1
    assert "no ticker for CIK 47111" in capsys.readouterr().err and not (tmp_path / "outputs").exists()


def test_an_interrupted_publication_leaves_the_previous_run_current_and_whole(tmp_path, monkeypatch, capsys, store):
    # Codex T3, T6: a failure while writing leaves no new run; a failure moving the pointer leaves it on the old run.
    out = tmp_path / "out"
    assert cli.main(command(store, "--out", str(out))) == 0
    before, (pointer, run) = listing(out), current(out)

    def broken(*_):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(excel, "content_hash", broken)
        assert cli.main(command(store, "--out", str(out))) == 1
    assert "disk full; the current run is unchanged" in capsys.readouterr().err
    assert listing(out) == before and sorted(p.name for p in (out / "runs").iterdir()) == [run.name]
    with monkeypatch.context() as m:
        m.setattr(cli.os, "replace", broken)
        assert cli.main(command(store, "--out", str(out))) == 1
    err = capsys.readouterr().err
    assert "was written, but" in err and "could not be updated (disk full)" in err
    assert current(out) == (pointer, run) and all(sha256(out / k) == v for k, v in before.items())
    new = [p for p in (out / "runs").iterdir() if p != run]
    assert len(new) == 1 and sorted(p.name for p in new[0].iterdir()) == sorted(FILES)
    assert sorted(p.name for p in out.iterdir()) == [cli.CURRENT, "runs"]  # no temporary pointer left


def test_an_export_that_fails_validation_says_so_and_is_never_current(tmp_path, monkeypatch, capsys, store):
    # Codex T4: a Python-only benchmark failure leaves the workbook's own flags clear, so the export says it failed:
    # exit 2, files written, the Inputs sheet's validation in red and the run record. Codex AA4 (D-060), reversing
    # T4's pointer rule: the failed run is kept at runs/<run id>, and current.json is left exactly as it was.
    out = tmp_path / "out"
    assert cli.main(command(store, "--out", str(out))) == 0
    before, (_, passed) = (out / cli.CURRENT).read_bytes(), current(out)
    capsys.readouterr()
    real = cli.benchmark.compare_with_bridge

    def failing(*args, **kwargs):
        bench, bridged = real(*args, **kwargs)
        bench = bench.copy()
        bench.loc[bench.index[-1], "status"] = "fail"
        return bench, bridged

    monkeypatch.setattr(cli.benchmark, "compare_with_bridge", failing)
    assert cli.main(command(store, "--out", str(out))) == 2
    printed = capsys.readouterr().out
    assert "validation: FAILED: engine checks 95/95, D-006 benchmark 5/6; benchmark " in printed
    assert f"current run unchanged: {out / cli.CURRENT} still names the previous run (validation failed)" in printed
    assert (out / cli.CURRENT).read_bytes() == before
    (run,) = set((out / "runs").iterdir()) - {passed}
    record = json.loads((run / cli.RUN_RECORD).read_text())
    assert record["validation"]["status"] == "failed"
    assert len(record["validation"]["benchmark"]["failed"]) == 1 and not record["validation"]["checks"]["failed"]
    cell = inputs_value(load_workbook(run / cli.WORKBOOK), "validation")
    assert cell.value.startswith("FAILED") and cell.fill.start_color.rgb.endswith("FFC7CE")
    # In a folder no run has passed in, a failed run leaves no pointer at all.
    fresh = tmp_path / "fresh"
    assert cli.main(command(store, "--out", str(fresh))) == 2
    assert "is not written: no run here passed (validation failed)" in capsys.readouterr().out
    assert not (fresh / cli.CURRENT).exists() and len(list((fresh / "runs").iterdir())) == 1
