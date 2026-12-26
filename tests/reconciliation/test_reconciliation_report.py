"""The reconciliation report (M2 increment 7b, D-054; Codex Y1-Y7): the cell-level comparison and its scope, and
`aegis workbook --reconcile` on the committed Hershey fixture with the pinned LibreOffice."""

import csv
import json
from pathlib import Path

import duckdb
import pytest
from test_model_hsy import hsy, model_nov  # noqa: F401  (fixtures)
from test_workbook_command import FILES, command, current, inputs_value, listing, sha256, store  # noqa: F401

from aegis import cli, runrecord
from aegis.export import recalc
from aegis.export import reconciliation as rc
from aegis.export.reconciliation import Cell

BASE = 2025
FORECAST = [{"group": "IS", "line": "revenue", "fiscal_year": 2026, "value": "100.0"},
            {"group": "BS", "line": "cash", "fiscal_year": 2025, "value": "50.0"},
            {"group": "VALVE", "line": "draw", "fiscal_year": 2026, "value": "7.5"},
            {"group": "DEBT", "line": "note-a.closing", "fiscal_year": 2026, "value": "300.0"}]  # fmt: skip
HISTORY = [{"statement": "IS", "line": "revenue", "fiscal_year": BASE, "value": 90.0},
           {"statement": "BS", "line": "total_assets", "fiscal_year": BASE, "value": 400.0},
           {"statement": "IS", "line": "revenue", "fiscal_year": 2024, "value": 80.0}]  # fmt: skip
CELLS = [Cell("IS", "D2", "revenue", 2026), Cell("IS", "C2", "revenue", BASE), Cell("BS", "C2", "cash", BASE),
         Cell("BS", "C30", "reported:total_assets", BASE), Cell("Valve", "D9", "draw", 2026),
         Cell("Valve", "D20", "commercial_paper:due", 2026), Cell("Valve", "D30", "to_expiry", 2026),
         Cell("Debt", "D7", "note-a:closing", 2026), Cell("Checks", "D3", "bounds:x", 2026),
         Cell("Inputs", "B16", "flags", None)]  # fmt: skip
WORKBOOK = {("IS", "D2"): 100.0, ("IS", "C2"): 90.0, ("BS", "C2"): 50.0, ("BS", "C30"): 400.0, ("Valve", "D9"): 7.5}


def reader(values):
    def value(sheet, cell):
        if (sheet, cell) not in values:
            raise ValueError(f"{sheet}!{cell}: no cached number")
        return values[(sheet, cell)]

    return value


def statuses(rows):
    return {(r["sheet"], r["cell"]) if r["cell"] else ("missing", r["line"]): r["status"] for r in rows}


def test_each_cell_is_compared_through_the_keys_the_run_names():
    rows, summary = rc.reconcile(CELLS, FORECAST, HISTORY, BASE, reader(WORKBOOK))
    got = statuses(rows)
    assert [got[(c.sheet, c.cell)] for c in CELLS] == ["pass"] * 5 + ["out of scope"] * 5
    by_cell = {(r["sheet"], r["cell"]): r for r in rows}
    assert by_cell[("BS", "C30")]["key_source"] == by_cell[("IS", "C2")]["key_source"] == "history"
    assert by_cell[("BS", "C2")]["key_source"] == "forecast"  # the base year's balance sheet is the engine's too
    assert {by_cell[(c.sheet, c.cell)]["group"] for c in CELLS[5:]} == {"TIERS", "VALVE_STEPS", "NOTES", "CHECKS",
                                                                          "COUNTS"}  # fmt: skip
    assert all(by_cell[(c.sheet, c.cell)]["residual"] == "" for c in CELLS[5:])  # Codex Y6: blank, not 0
    assert len(rows) == len(CELLS)  # the DEBT value is out of scope, not missing
    assert (summary["numbers"], summary["compared"], summary["eligible"], summary["problems"]) == (rc.PASSED, 5, 10, 0)
    assert summary["largest_residual"] == 0.0 and summary["groups"]["NOTES"]["largest_residual"] is None
    assert "not reconciled here" in summary["groups"]["NOTES"]["note"]


def test_the_tolerance_is_validation_section_3():
    assert (rc.ABS_FLOOR, rc.REL) == (1e-6, 1e-12)  # $1 and a relative 1e-12, the currency lines' row
    allowed = rc.tolerance(100.0, 100.0)
    assert allowed == 1e-6 + 1e-12 * 100.0
    for moved, status in ((allowed * 0.999, "pass"), (allowed * 1.001, "fail")):
        rows, summary = rc.reconcile(CELLS[:1], FORECAST[:1], [], BASE, reader({("IS", "D2"): 100.0 + moved}))
        assert rows[0]["status"] == status
        assert summary["numbers"] == (rc.PASSED if status == "pass" else rc.FAILED)


@pytest.mark.parametrize(
    ("cells", "forecast", "values", "expected"),
    [
        # a second cell for the same key: both are refused
        ([CELLS[0], Cell("IS", "E2", "revenue", 2026)], FORECAST[:1], {("IS", "D2"): 100.0, ("IS", "E2"): 100.0},
         {("IS", "D2"): "duplicate", ("IS", "E2"): "duplicate"}),
        # an engine value no cell holds
        ([], FORECAST[:1], {}, {("missing", "revenue"): "missing"}),
        # a statement cell that keys nothing (not the base year, not an engine line)
        ([Cell("IS", "D9", "made_up", 2026)], [], {}, {("IS", "D9"): "unmatched"}),
        # no cached number in the recalculated copy
        ([CELLS[0]], FORECAST[:1], {}, {("IS", "D2"): "fail"}),
        # an engine value that is not a number
        ([CELLS[0]], [dict(FORECAST[0], value="")], {("IS", "D2"): 100.0}, {("IS", "D2"): "fail"}),
    ],
)  # fmt: skip
def test_duplicates_missing_values_and_unkeyed_cells_fail(cells, forecast, values, expected):
    rows, summary = rc.reconcile(cells, forecast, HISTORY, BASE, reader(values))
    assert statuses(rows) == expected and summary["numbers"] == rc.FAILED and summary["problems"] == len(expected)


def test_nothing_compared_is_no_pass():
    _, summary = rc.reconcile(CELLS[7:], [], [], BASE, reader({}))
    assert summary["compared"] == 0 and summary["numbers"] == rc.FAILED and summary["largest_residual"] is None


def test_without_reconcile_the_record_says_not_run(tmp_path, monkeypatch, store):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    assert cli.main(command(store, "--out", "out")) == 0
    pointer, run = current(tmp_path / "out")
    record = json.loads((run / cli.RUN_RECORD).read_text())
    assert record["reconciliation"] == {"status": rc.NOT_RUN} and pointer["reconciliation"] == rc.NOT_RUN
    assert record["record_version"] == runrecord.RECORD_VERSION == 3 and sorted(
        p.name for p in run.iterdir()
    ) == sorted(FILES)


def test_reconcile_without_the_pinned_libreoffice_publishes_nothing(tmp_path, monkeypatch, capsys, store):  # noqa: F811
    # Codex Y4: refused before anything is written, absent or a different build.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(recalc.SOFFICE, str(tmp_path / "no-such-soffice"))
    assert cli.main(command(store, "--out", "out", "--reconcile")) == 1
    assert "LibreOffice is not installed" in capsys.readouterr().err and not (tmp_path / "out").exists()
    monkeypatch.setattr(recalc, "find", lambda: Path("/bin/sh"))
    monkeypatch.setattr(recalc, "version", lambda soffice, profile: ("7.6.0.1", "0" * 40))
    assert cli.main(command(store, "--out", "out", "--reconcile")) == 1
    assert "the pin is 26.8.3.1" in capsys.readouterr().err and not (tmp_path / "out").exists()


def read(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


@pytest.mark.libreoffice
def test_reconcile_publishes_the_recalculated_copy_and_the_report(tmp_path, monkeypatch, capsys, libreoffice, store):  # noqa: F811
    # Codex Y1, Y2, Y6, Y7: both workbooks kept with their own SHA-256; every formula cell in the report; the
    # statements and the valve compared, the rest out of scope; health apart; the pointer and the index say so.
    monkeypatch.chdir(tmp_path)
    assert cli.main(command(store, "--out", "out", "--reconcile")) == 0
    printed = capsys.readouterr().out
    pointer, run = current(tmp_path / "out")
    record = json.loads((run / cli.RUN_RECORD).read_text())
    r = record["reconciliation"]
    assert r["status"] == pointer["reconciliation"] == rc.PASSED and "passed for reported scope" in printed
    assert sorted(p.name for p in run.iterdir()) == sorted([*FILES, rc.RECALCULATED, rc.REPORT])
    assert r["recalculated"]["sha256"] == sha256(run / rc.RECALCULATED) != record["workbook"]["sha256"]
    assert r["report"]["sha256"] == sha256(run / rc.REPORT) and pointer["recalculated"].endswith(rc.RECALCULATED)
    assert r["libreoffice"] == {"version": recalc.PINNED_VERSION, "build": recalc.PINNED_BUILD}
    assert r["health"]["status"] == "clean" and not any(r["health"]["counts"].values())
    rows = read(run / rc.REPORT)
    manifest = read(run / cli.MANIFEST)
    assert len(rows) == len(manifest) == r["eligible"] == record["workbook"]["formula_cells"]
    assert [(x["sheet"], x["cell"]) for x in rows] == [(m["sheet"], m["cell"]) for m in manifest]
    groups = r["groups"]
    assert all(groups[g]["compared"] == groups[g]["cells"] == groups[g]["passed"] for g in rc.IN_SCOPE)
    assert r["compared"] == sum(groups[g]["cells"] for g in rc.IN_SCOPE) and r["problems"] == 0
    assert all(groups[g]["compared"] == 0 and groups[g]["out_of_scope"] == groups[g]["cells"] for g in rc.OUT_OF_SCOPE
               if g in groups)  # fmt: skip
    engine = {(x["group"], x["line"], int(x["fiscal_year"])) for x in read(run / runrecord.FORECAST)
              if x["group"] in rc.IN_SCOPE}  # fmt: skip
    assert sum(x["key_source"] == "forecast" for x in rows) == len(engine)  # each engine value, one cell
    assert {x["status"] for x in rows} == {"pass", "out of scope"}
    assert 0 < r["largest_residual"] <= 1e-9
    target = tmp_path / "index.duckdb"
    assert cli.main(["runs", "--outputs", ".", "--index", str(target)]) == 0
    con = duckdb.connect(str(target), read_only=True)
    indexed = con.execute("SELECT reconciliation, reconciliation_compared, reconciliation_eligible, "
                          "reconciliation_largest_residual FROM model_run").fetchall()  # fmt: skip
    con.close()
    assert indexed == [(rc.PASSED, r["compared"], r["eligible"], r["largest_residual"])]


@pytest.mark.libreoffice
@pytest.mark.parametrize("cause", ["numbers", "health"])
def test_a_failed_reconciliation_is_kept_not_current(tmp_path, monkeypatch, capsys, libreoffice, store, cause):  # noqa: F811
    # Codex Y4: exit 2; the failed run's folder and report stay; current.json still names the previous run. Either a
    # residual beyond §3 or a workbook-health problem fails it (Y6: reported apart, both required).
    monkeypatch.chdir(tmp_path)
    assert cli.main(command(store, "--out", "out")) == 0
    before, run = current(tmp_path / "out")
    if cause == "numbers":
        monkeypatch.setattr(rc, "ABS_FLOOR", -1.0)  # no residual can pass
    else:
        real = recalc.health
        monkeypatch.setattr(recalc, "health", lambda *a: real(*a) | {"errors": [("IS", "D2", "#REF!")]})
    assert cli.main(command(store, "--out", "out", "--reconcile")) == 2
    assert "current run unchanged" in capsys.readouterr().out
    assert current(tmp_path / "out") == (before, run)
    failed = [p for p in (tmp_path / "out/runs").iterdir() if p != run]
    assert len(failed) == 1
    record = json.loads((failed[0] / cli.RUN_RECORD).read_text())
    assert record["reconciliation"]["status"] == rc.FAILED
    reported = {x["status"] for x in read(failed[0] / rc.REPORT)}
    if cause == "numbers":
        assert reported == {"fail", "out of scope"}
    else:
        assert reported == {"pass", "out of scope"} and record["reconciliation"]["numbers"] == rc.PASSED
        health = record["reconciliation"]["health"]
        assert (health["status"], health["first"]) == ("problems", [["IS", "D2", "#REF!"]])
        assert health["counts"] == dict.fromkeys(health["counts"], 0) | {"errors": 1}
    target = tmp_path / "index.duckdb"
    assert cli.main(["runs", "--outputs", ".", "--index", str(target)]) == 0  # both runs are records
    con = duckdb.connect(str(target), read_only=True)
    states = sorted(con.execute("SELECT reconciliation, reconciliation_compared FROM model_run").fetchall(), key=str)
    con.close()
    assert states == sorted([(rc.FAILED, record["reconciliation"]["compared"]), (rc.NOT_RUN, None)], key=str)
