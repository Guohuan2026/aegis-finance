"""Slice 8a: the app page's verified views (D-172, Codex AAB) on synthetic exports, tampered ones included, plus
the public copy of the real logged export (D-241). Exposures are SIMULATED."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import duckdb
import pytest

from aegis import runlog
from aegis.app import views
from aegis.export import powerbi as pb
from aegis.portfolio.book import Pin
from aegis.portfolio.exposures import G4_NOTES
from tests.test_powerbi import RANKED, RULES, sources


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def relog(folder: Path, log: Path) -> Pin:
    files = json.loads((folder / "manifest.json").read_text())["files"]
    result = {"manifest_sha256": _sha(folder / "manifest.json"), "files": files, "exit": 0}
    e = runlog.result_of(runlog.evidence("export powerbi", 47111, date(2026, 11, 28), {}, {}, result, log=log), log)
    return Pin(e["entry_id"], e["result_sha256"], e["as_of"], e["command"])


def export(tmp_path: Path, mutate=None):
    t, w, x = mutate(*sources()) if mutate else sources()
    folder, log = tmp_path / "powerbi", tmp_path / "run_log.jsonl"
    pb.write(pb.build(t, w, x, RANKED, RULES), folder, {"treasury": {"entry_id": "t" * 64}, "ranked": {"sha256": "r"}})
    return folder, log, relog(folder, log)


def remanifest(folder: Path, change) -> None:
    m = json.loads((folder / "manifest.json").read_text())
    change(m)
    for name in m["files"]:
        if (folder / name).exists():
            m["files"][name]["sha256"] = _sha(folder / name)
    (folder / "manifest.json").write_text(json.dumps(m, indent=2, sort_keys=True) + "\n")


def _append(path: Path, data: bytes) -> None:
    path.write_bytes(path.read_bytes() + data)


@pytest.fixture
def ex(tmp_path):
    folder, log, pin = export(tmp_path)
    return views.load(folder, log, pin)


def test_the_pins_name_the_logged_exports_and_the_page_shows_design_v2():
    v1, v2 = views.EXPORTS["v1"], views.EXPORTS["v2"]
    assert v1.entry_id.startswith("2db799321329") and v1.result_sha256.startswith("956fcfdcdefe")
    assert v2.entry_id.startswith("bf47b543c90a") and v2.result_sha256.startswith("b3f52e678891")
    assert {(p.as_of, p.command) for p in (v1, v2)} == {("2026-11-28", "export powerbi")}
    assert v2 == views.EXPORT
    assert [p.as_posix() for p in (views.FOLDER, views.LOG)] == [
        "data/public/powerbi_v2", "data/public/powerbi_v2_log.jsonl"]  # fmt: skip


def test_a_clean_export_loads_typed(ex):
    assert {k: len(v) for k, v in ex.tables.items()}["fact_treasury"] == 18
    row = ex.tables["fact_treasury"][0]
    assert isinstance(row["issuer_key"], str) and isinstance(row["fiscal_year_end"], date)
    assert all(isinstance(r["funded"], int) for r in ex.tables["fact_exposure"])


def test_a_file_that_the_mac_hides_in_the_folder_is_not_read(tmp_path):
    folder, log, pin = export(tmp_path)
    before = views.load(folder, log, pin)
    (folder / ".DS_Store").write_text("x")  # the Finder leaves one when the folder is opened
    assert views.load(folder, log, pin) == before


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (lambda f: _append(f / "fact_watch.csv", b"x\n"), "fact_watch.csv differs"),
        (lambda f: _append(f / "dim_issuer.parquet", b"0"), "dim_issuer.parquet differs"),
        (lambda f: (f / "notes.txt").write_text("x"), "folder's files differ"),
        (lambda f: (f / "fact_signal.csv").unlink(), "folder's files differ"),
        (lambda f: (f / "manifest.json").write_text((f / "manifest.json").read_text() + " "), "manifest.json differs"),
        (lambda f: (f / "manifest.json").unlink(), "manifest.json is missing"),
    ],
)  # fmt: skip
def test_a_tampered_export_is_refused(tmp_path, damage, message):
    folder, log, pin = export(tmp_path)
    damage(folder)
    with pytest.raises(views.ExportError, match=message):
        views.load(folder, log, pin)


def test_a_wrong_or_missing_entry_is_refused(tmp_path):
    folder, log, pin = export(tmp_path)
    with pytest.raises(views.ExportError, match="not the approved export"):
        views.load(folder, log, Pin(pin.entry_id, "0" * 64, pin.as_of, pin.command))
    with pytest.raises(views.ExportError, match="cannot be read"):
        views.load(folder, log, Pin("f" * 64, pin.result_sha256, pin.as_of, pin.command))
    with pytest.raises(views.ExportError, match="cannot be read"):
        views.load(folder, tmp_path / "none.jsonl", pin)


@pytest.mark.parametrize(
    "damage",
    ["an id that is no text", "a folder for a file", "no folder", "a table that is no table", "a short manifest"],
)
def test_whatever_cannot_be_read_is_an_export_error(tmp_path, damage):
    folder, log, pin = export(tmp_path)
    if damage == "an id that is no text":
        log.write_text('{"event": "evidence", "entry_id": null}\n' + log.read_text())
    elif damage == "a folder for a file":
        (folder / "dim_issuer.csv").unlink()
        (folder / "dim_issuer.csv").mkdir()
    elif damage == "no folder":
        folder = tmp_path / "none"
    elif damage == "a table that is no table":  # logged as it is, and still nothing to read
        (folder / "dim_issuer.parquet").write_text("x")
        remanifest(folder, lambda m: None)
        pin = relog(folder, log)
    else:  # logged as it is, and still no manifest
        (folder / "manifest.json").write_text("{}")
        body = json.loads(log.read_text())["result"] | {"manifest_sha256": _sha(folder / "manifest.json")}
        e = runlog.evidence("export powerbi", 47111, date(2026, 11, 28), {}, {}, body, log=log)
        line = runlog.result_of(e, log)
        pin = Pin(e, line["result_sha256"], line["as_of"], line["command"])
    with pytest.raises(views.ExportError):
        views.load(folder, log, pin)


def test_the_exports_entry_must_be_an_evidence_line(tmp_path):
    folder, log, pin = export(tmp_path)
    log.write_text(json.dumps(json.loads(log.read_text()) | {"event": "finished", "outcome": "shown"}) + "\n")
    with pytest.raises(views.ExportError, match="is not an evidence line"):
        views.load(folder, log, pin)


def test_a_logged_manifest_missing_a_table_is_refused(tmp_path):
    folder, log, _ = export(tmp_path)
    remanifest(folder, lambda m: m["files"].pop("dim_signal.csv"))
    with pytest.raises(views.ExportError, match="does not list the nine tables"):
        views.load(folder, log, relog(folder, log))


def test_columns_out_of_the_schema_order_are_refused(tmp_path):
    folder, log, _ = export(tmp_path)
    path = folder / "dim_signal.parquet"
    con = duckdb.connect()
    con.execute(f"create table t as select * from read_parquet('{path}')")
    con.execute(f"copy (select meaning, * exclude (meaning) from t) to '{path}' (format parquet)")
    con.close()
    remanifest(folder, lambda m: None)
    with pytest.raises(views.ExportError, match="dim_signal: columns"):
        views.load(folder, log, relog(folder, log))


def test_the_watchlist_orders_by_state_breadth_and_position(tmp_path):
    def beta_on(t, w, x):
        for r in w["rows"]:
            if r["cik"] == "22":
                r["watch"] = "on"
                r["state"] = "fired" if r["signal"] in ("S1", "S2", "S3") else "cleared"
        for r in x["rows"]:
            if r["cik"] == 22:
                r["watch"] = "on"
        return t, w, x

    folder, log, pin = export(tmp_path, beta_on)
    v = views.watchlist(views.load(folder, log, pin))
    assert [r["name"] for r in v["rows"]] == ["BETA CO", "ALPHA CO", "GAMMA CO", "Hershey"]  # breadth 3 before 2
    assert v["counts"] == {"on": 2, "indeterminate": 0, "off": 0, "not assessed": 1}  # the reference left out


def test_the_watchlist_counts_and_coverage(ex):
    v = views.watchlist(ex)
    assert [r["name"] for r in v["rows"]] == ["ALPHA CO", "BETA CO", "GAMMA CO", "Hershey"]
    assert v["counts"] == {"on": 1, "indeterminate": 1, "off": 0, "not assessed": 1}
    alpha, ref = v["rows"][0], v["rows"][-1]
    assert (alpha["fired_dimensions"], alpha["signals_assessed"], alpha["signals"]) == (2, 6, 7)
    assert ref["reference"] and ref["watch_state"] == "indeterminate"


def test_the_issuer_drilldown(ex):
    a = views.issuer(ex, "0000000011")
    assert a["issuer"]["name"] == "ALPHA CO" and a["watch"]["watch_state"] == "on"
    assert [s["signal"] for s in a["signals"]] == [f"S{i}" for i in range(1, 8)]
    assert {s["signal"]: s["dimension"] for s in a["signals"]}["S3"] == "debt_service"
    assert len(a["treasury"]) == 6 and [r["fiscal_year_end"] for r in a["treasury"][:2]] == [
        date(2024, 12, 31),
        date(2025, 12, 31),
    ]
    gap = next(r for r in a["treasury"] if not r["available"])
    assert gap["value_text"] is None and gap["why"] == "absent" and gap["unit"] == "x"
    assert [x["facility_type"] for x in a["exposures"]] == ["revolver", "term_loan"]
    ref = views.issuer(ex, 47111)
    assert ref["issuer"]["reference"] and ref["exposures"] == [] and len(ref["signals"]) == 7
    for bad in ("99", "abc"):
        with pytest.raises(ValueError, match="not in the export"):
            views.issuer(ex, bad)


def test_the_book_totals_by_watch_state(ex):
    rows = {r["watch_state"]: r for r in views.book(ex)["rows"]}
    assert list(rows) == ["on", "indeterminate", "off", "not assessed", "all"]
    assert rows["on"] == {"watch_state": "on", "issuers": 1, "facilities": 2, "commitment": 400, "funded": 220,
                          "undrawn": 180}  # fmt: skip
    assert rows["off"]["facilities"] == 0 and rows["off"]["funded"] == 0
    assert (rows["all"]["issuers"], rows["all"]["facilities"], rows["all"]["funded"], rows["all"]["undrawn"]) == (
        3,
        6,
        660,
        540,
    )
    assert rows["all"]["commitment"] == sum(
        rows[s]["commitment"] for s in ("on", "indeterminate", "off", "not assessed")
    )


def test_the_book_by_who_counts(tmp_path):
    def counted(t, w, x):
        w["count"] = {"counted": ["11"]}  # BETA is eligible and still not counted
        return t, w, x

    folder, log, pin = export(tmp_path, counted)
    ex = views.load(folder, log, pin)
    by = {r["count"]: r for r in views.book(ex)["by_count"]}
    assert list(by) == ["counted", "admitted, not counted", "all"] and [r["issuers"] for r in by.values()] == [1, 2, 3]
    assert (by["counted"]["funded"], by["admitted, not counted"]["funded"], by["all"]["funded"]) == (220, 440, 660)
    ex.tables["dim_issuer"][0]["final_count"] = None  # neither counted nor not: its amounts must not vanish
    with pytest.raises(views.ExportError, match="do not add up"):
        views.book(ex)


def test_book_totals_must_equal_the_logged_measures(tmp_path):
    folder, log, _ = export(tmp_path)
    remanifest(folder, lambda m: m["measures"].update({"Simulated funded exposure (USD)": "1"}))
    ex = views.load(folder, log, relog(folder, log))
    with pytest.raises(views.ExportError, match="differ from the export's measures"):
        views.book(ex)


def test_the_quality_panel(ex):
    q = views.quality(ex)
    assert q["rows"] == [{"tool": "funding", "values": 12, "unavailable": 0}, {"tool": "leverage", "values": 6,
                         "unavailable": 6}]  # fmt: skip
    assert (q["values"], q["unavailable"], q["admitted"], q["eligible"], q["final_count"]) == (18, 6, 3, 2, 0)
    assert q["sources"] == {"treasury": "t" * 64} and q["dax_verified"] is False and q["export_entry"] == ex.entry_id


def test_every_view_carries_the_labels(ex):
    simulated, g4, monitor = views.banner(ex)
    assert "SIMULATED" in simulated and g4 == ex.manifest["g4_note"] and "not a rating" in monitor
    for v in (views.watchlist(ex), views.issuer(ex, 11), views.book(ex), views.quality(ex)):
        assert v["banner"] == (simulated, g4, monitor)


def test_the_public_copy_is_the_logged_export():
    (line,) = runlog.read_log(views.LOG)
    assert line["entry_id"] == views.EXPORT.entry_id == runlog.entry_id_of(line)
    local = pb.FOLDERS["v2"]
    if not (local / "manifest.json").exists():
        pytest.skip("the export itself is local data")
    names = {p.name for p in local.iterdir()}
    assert names == {p.name for p in views.FOLDER.iterdir()} and len(names) == 19
    assert all((local / n).read_bytes() == (views.FOLDER / n).read_bytes() for n in names)
    assert runlog.evidence_of(views.EXPORT.entry_id) == line


def test_each_parquet_file_says_what_its_csv_file_says():
    """Nobody reads a parquet file by eye, so the release rule names it as the same table as its CSV file (D-241)."""
    con = duckdb.connect()
    for t in pb.SCHEMA:
        file = views.FOLDER / t.name
        typed = con.execute(f"select * from read_parquet('{file}.parquet')").fetchall()
        text = con.execute(f"select * from read_csv('{file}.csv', all_varchar=true, header=true)").fetchall()
        assert len(typed) == len(text) > 0
        for a, b in zip(typed, text, strict=True):
            for x, y in zip(a, b, strict=True):
                same = y is None if x is None else float(y) == x if isinstance(x, float) else y == (
                    str(x).lower() if isinstance(x, bool) else str(x))  # fmt: skip
                assert same, (t.name, x, y)


def test_the_real_logged_export():
    ex = views.load()
    assert views.watchlist(ex)["counts"] == {"on": 2, "indeterminate": 20, "off": 1, "not assessed": 23}
    assert views.watchlist(ex)["banner"][1] == G4_NOTES["v2"]
    every = views.book(ex)["rows"][-1]
    assert (every["issuers"], every["facilities"]) == (46, 76)
    assert (every["commitment"], every["funded"], every["undrawn"]) == (13202500000, 7440200000, 5762300000)
    assert [(r["count"], r["issuers"], r["facilities"]) for r in views.book(ex)["by_count"]] == [
        ("counted", 23, 38), ("admitted, not counted", 23, 38), ("all", 46, 76)]  # fmt: skip
    q = views.quality(ex)
    assert (q["values"], q["unavailable"]) == (4096, 1654)
    assert (q["admitted"], q["eligible"], q["final_count"]) == (46, 23, 23)
    assert views.issuer(ex, 47111)["exposures"] == []


@pytest.mark.skipif(not (pb.FOLDERS["v1"] / "manifest.json").exists(), reason="the logged export is local data")
def test_design_v1s_export_can_still_be_shown():
    ex = views.load(pb.FOLDERS["v1"], runlog.LOG, views.EXPORTS["v1"])
    assert views.watchlist(ex)["counts"] == {"on": 1, "indeterminate": 9, "off": 1, "not assessed": 10}
    assert views.watchlist(ex)["banner"][1] == G4_NOTES["v1"]
    every, q = views.book(ex)["rows"][-1], views.quality(ex)
    assert (every["issuers"], every["facilities"]) == (21, 36)
    assert (every["commitment"], every["funded"], every["undrawn"]) == (6448500000, 3701000000, 2747500000)
    assert (q["values"], q["unavailable"], q["admitted"], q["eligible"]) == (1871, 747, 21, 11)
