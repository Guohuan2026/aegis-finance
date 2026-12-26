"""`aegis reproduce` (M6 increment 3, D-239): Hershey's case rebuilt from the public files to the approved results.

The whole reproduction runs once here, offline, with the real commands; the other tests change one thing at a time."""

import csv
import hashlib
import importlib.util
import json
import shutil
import socket
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest

from aegis import cli, release, reproduce, runlog, runrecord
from aegis.app import views
from aegis.deliver import committee
from aegis.export import native, powerbi
from tests.test_app_views import export

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data/raw/sec/2026-11-25/companyfacts/companyfacts_HSY_CIK0000047111.json"
REAL = ROOT / "outputs/run_log.jsonl"
RUN = "outputs/hsy/runs/20261202T210421.356488Z-623c2fe45b7c"
CLEAN = {"state": "clean", "commit": "a" * 40, "dirty_paths": []}


def problems_of(folder: Path) -> list[str]:
    return cli.report_problems(folder, reproduce.EXTRACT)


CUT = {i for i in json.loads((ROOT / reproduce.INDEX).read_text())["cut_lines"]}


def no_network(*_):
    raise AssertionError("the reproduction asked for a network connection")


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    with pytest.MonkeyPatch.context() as m:
        m.chdir(ROOT)
        m.setattr(socket.socket, "connect", no_network)
        m.setattr(socket, "getaddrinfo", no_network)
        for name in ("SEC_USER_AGENT", "FRED_API_KEY"):
            m.delenv(name, raising=False)
        m.setattr(runrecord, "code_version", lambda root=None: dict(CLEAN))
        return reproduce.run(tmp_path_factory.mktemp("case") / "a folder" / "out", cli.main, problems_of)


@pytest.fixture
def index():
    return json.loads((ROOT / reproduce.INDEX).read_text())


@pytest.fixture
def copy(tmp_path):
    shutil.copytree(ROOT / reproduce.PUBLIC, tmp_path / reproduce.PUBLIC)
    return tmp_path


def pin(monkeypatch, root):
    """Name the changed manifest and index in the code, so that the checks behind the pins are reached."""
    pins = {p: hashlib.sha256((root / p).read_bytes()).hexdigest() for p in reproduce.PINS}
    monkeypatch.setattr(reproduce, "PINS", pins)


def test_hersheys_case_is_rebuilt_to_the_approved_results(made, index):
    assert made.problems == []
    assert len(made.checksums) == len(index["forecasts"]) + len(index["results"]) == 6 + 15
    assert all(c["approved"] == c["rebuilt"] for c in made.checksums.values())
    checked = [n for n, v in made.reports.items() if v == "0 problems"]
    assert checked == list(index["reports"]) and len(checked) == 9
    named = {n: v for n, v in made.reports.items() if n not in checked}
    assert len(named) == len(index["reports_not_checked"]) == 5 and len(index["results_not_here"]) == 3
    for name, why in index["reports_not_checked"].items():  # a published copy may leave these out (H3; Codex BAV3)
        assert named[name] == f"{'not checked' if (ROOT / name).is_dir() else 'not in this copy'}: {why}"
        assert why.startswith("it needs")
    assert made.lines[:2] == [
        "public files: 4 of 4 match their manifest; 21 approved entries match their own hashes",
        "  and 1 matches the hash of its result only: a private folder was cut from its paths"]  # fmt: skip
    assert "approved reports: 9 of 9 checked, each figure read again from the approved entries" in made.lines


def test_the_workbook_checked_in_excel_is_the_one_this_code_builds(made, index, tmp_path, monkeypatch):
    """Microsoft Excel opened it, recalculated it with one input changed, and saved it (D-243). If this test fails
    because the workbook, the list or the engine's numbers changed, the check in Excel must be done again."""
    monkeypatch.chdir(ROOT)
    argv = ["excel", "prepare", "--db", made.out / "case.duckdb", "--cik", "47111", "--as-of", "2026-11-28",
            "--assumptions", "configs/assumptions/hsy_base.toml", "--run-root", made.out / reproduce.BASE,
            "--out", tmp_path / "excel"]  # fmt: skip
    assert cli.main([str(a) for a in argv]) == 0
    asked = json.loads((tmp_path / "excel" / native.EXPECTED).read_text())
    logged = json.loads((ROOT / "data/public/excel_check.json").read_text())
    assert (logged["status"], logged["problems"]) == (native.PASSED, [])
    today = native.published(reproduce.run_folder(made.out, reproduce.BASE))
    assert logged["workbook"]["run_id"] == index["forecasts"][reproduce.BASE]["approved_run"]
    assert logged["workbook"]["content_checksum"] == native.content_checksum(today.path)
    assert logged["change"] == asked["change"] | {"from": pytest.approx(asked["change"]["from"], rel=1e-9)}
    formats = [today.workbook[r["sheet"]][r["cell"]].number_format for r in asked["look"]]
    assert logged["look"] == [r | {"number_format": f} for r, f in zip(asked["look"], formats, strict=True)]
    assert logged["engine_checksum"] == {n: native.checksum(rows) for n, rows in asked["engine"].items()}
    assert set(logged) == {"check", "status", "workbook", "list_sha256", "prepared_at", "change", "look",
                           "engine_checksum", "files", "problems"}  # fmt: skip
    assert set(logged["workbook"]) == {"run_id", "sha256", "content_sha256", "content_checksum"}
    assert set(logged["files"]) == set(native.FILES)
    for name, f in logged["files"].items():
        assert set(f) == {"sha256", "saved_by", "formulas", "typed", "engine", "libreoffice"}
        assert set(f["saved_by"]) == {"application", "version", "calculation_engine", "saved_at"}  # no account
        assert f["saved_by"]["application"] in native.APPLICATIONS
        assert f["saved_by"]["saved_at"] > logged["prepared_at"][:19]
        assert (f["formulas"], f["engine"]["compared"], f["libreoffice"]["compared"]) == (4411, 452, 4411)
        assert [t["cell"] for t in f["typed"]] == ([logged["change"]["cell"]] if name == "changed" else [])


def test_the_reproduction_stays_in_its_own_folder(made):
    names = {p.name for p in made.out.iterdir()}
    assert {"case.duckdb", "run_log.jsonl", reproduce.BASE, *reproduce.STRESSES} <= names
    used = [e for e in runlog.read_log(made.out / "run_log.jsonl") if e["event"] == runlog.EVIDENCE]
    assert used and all(e["inputs"]["db"]["path"] == str(made.out / "case.duckdb") for e in used if "db" in e["inputs"])
    record = json.loads(made.save(CLEAN).read_text())
    assert record["same"] is True and record["code"] == {"commit": "a" * 40, "state": "clean"}
    assert {"python", "duckdb", "numpy", "pandas"} <= set(record["packages"]) and record["platform"]


def test_a_changed_result_is_named_with_both_values(made, index, tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    out = tmp_path / "out"
    shutil.copytree(made.out, out)
    lines = [json.loads(line) for line in (out / "run_log.jsonl").read_text().splitlines()]
    for e in lines:
        if e.get("command") == "value wacc":
            e["result"]["wacc"]["wacc"] *= 1 + 1e-8  # the ninth digit
            e["result_sha256"] = runlog.result_hash(e["result"])
            e["entry_id"] = runlog.entry_id_of(e)
    (out / "run_log.jsonl").write_text("".join(json.dumps(e) + "\n" for e in lines))
    forecast = reproduce.run_folder(out, "hsy_downside") / runrecord.FORECAST
    forecast.write_text(forecast.read_text().replace("IS,revenue,2026,", "IS,revenue,2026,1", 1))
    report = reproduce.Report(out)
    reproduce.compare(report, index)
    assert (
        len(report.problems) == 2
        and ("forecast hsy_downside: 1 fields differ: IS.revenue FY2026: 12116.14448 approved, 112116.1445 rebuilt")
        in report.problems
    )
    (said,) = [p for p in report.problems if p.startswith("value wacc: 1 fields differ: wacc.wacc: ")]
    assert " approved, " in said and said.endswith(" rebuilt")
    assert sum(line.startswith("  DIFFERENT") for line in report.lines) == 2


@pytest.mark.parametrize("kind", ["missing", "extra", "checksum"])
def test_the_index_and_the_results_must_name_the_same_things(made, index, monkeypatch, kind):
    monkeypatch.chdir(ROOT)
    if kind == "missing":
        index["results"]["value price"] = {"entry": index["results"]["value dcf"]["entry"], "checksum": "0" * 64}
    elif kind == "extra":
        del index["results"]["value dcf"]
    else:  # a checksum typed into the index is not the approved entry's
        index["results"]["value dcf"]["checksum"] = "0" * 64
    report = reproduce.Report(made.out)
    reproduce.compare(report, index)
    said = {"missing": "value price: no result", "extra": "value dcf: not in the index",
            "checksum": "value dcf: CHECKSUMS.json does not give the checksum of the approved entry"}[kind]  # fmt: skip
    assert said in report.problems


def test_a_step_that_fails_ends_or_marks_the_reproduction(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    asked = []

    def broken(argv):
        asked.append(argv[0])
        print("no facts")
        return 1

    report = reproduce.run(tmp_path / "a", broken, problems_of)
    assert report.problems == ["build: exit 1, 0 expected: no facts"] and asked == ["build"]

    def raising(argv):
        raise SystemExit(2)

    assert reproduce.run(tmp_path / "b", raising, problems_of).problems == [
        "build: exit SystemExit, 0 expected: SystemExit: 2"
    ]
    with pytest.raises(FileExistsError):
        reproduce.run(tmp_path / "b", broken, problems_of)


def test_the_stress_runs_must_miss_the_benchmark_as_approved(tmp_path):
    steps = {name: (code, argv) for name, code, argv in reproduce.commands(tmp_path)}
    assert [n for n, (code, _) in steps.items() if code] == [f"run {n}" for n in reproduce.STRESSES]
    assert all(code == 2 for n, (code, _) in steps.items() if n[4:] in reproduce.STRESSES)
    for name, (_, argv) in steps.items():  # no step reads or writes the project's own database, log or runs
        own = {"build": ["--db"], "credit risk": ["--log"]}.get(
            name, ["--db", "--out"] if name.startswith("run ") else ["--db", "--log"]
        )
        assert all(argv[argv.index(o) + 1].startswith(str(tmp_path)) for o in own), name
    reading = ["credit metrics", "credit cfads", "liquidity quarterly", "liquidity covenant", "liquidity refinancing",
               "liquidity headroom", "value dcf", "value bridge", "value grid wacc-growth",
               "value grid margin-growth"]  # fmt: skip
    assert all(steps[n][1][steps[n][1].index("--run-root") + 1] == str(tmp_path / reproduce.BASE) for n in reading)


# ---- the public files


def test_a_file_that_the_mac_hides_in_a_folder_is_no_problem(copy):
    for folder in (reproduce.CASE, reproduce.FORECASTS):
        (copy / folder / ".DS_Store").write_text("x")  # the Finder leaves one when the folder is opened
    assert reproduce.public_files(copy) == []


def test_the_public_files_match_their_manifest_and_index(copy):
    assert reproduce.public_files(copy) == []


FORECASTS = ["a forecast", "a forecast's words", "no forecast", "one more forecast", "its checksum"]


@pytest.mark.parametrize("change", ["cut", "lost", "added", "line", "index", "id", "spaces", "uncut", "more", "place",
                                    *FORECASTS])  # fmt: skip
def test_a_changed_public_file_is_named(copy, monkeypatch, change):
    case, extract, index = (copy / p for p in (reproduce.CASE, reproduce.EXTRACT, reproduce.INDEX))
    listed = json.loads(index.read_text())
    if change == "cut":
        (case / reproduce.HQM).write_bytes((case / reproduce.HQM).read_bytes()[:-1])
        said = "hqm_24_28.xls: not the file its manifest describes"
    elif change == "lost":
        (case / reproduce.H15).unlink()
        said = "FRB_h15_extract.zip: missing"
    elif change == "added":
        (case / "notes.csv").write_text("x")
        said = "notes.csv: not in the manifest"
    elif change == "line":
        extract.write_text(extract.read_text().replace('"state": "clean"', '"state": "dirty"', 1))
        said = "is not as it was logged"
    elif change == "index":
        listed["entries"].pop(listed["results"]["value dcf"]["entry"])
        said = "its entries are not those CHECKSUMS.json lists"
    elif change == "spaces":  # the same words in every line, and still not the published file
        extract.write_text(extract.read_text() + "\n")
        said = "run_log_extract.jsonl: not the file CHECKSUMS.json describes"
    elif change == "uncut":  # a cut that nobody announced
        listed["cut_lines"] = {}
        said = "is cut where the index does not say so"
    elif change == "more":  # one more cut in the announced line
        extract.write_text(extract.read_text().replace('"treasury", "table"', f'"{reproduce.CUT}", "table"', 1))
        said = "is cut where the index does not say so"
    elif change in FORECASTS:
        file = copy / reproduce.FORECASTS / "hsy_downside.csv"
        said = "data/public/forecasts/hsy_downside.csv: not the approved run's file"
        if change == "a forecast":
            file.write_text(file.read_text().replace("IS,revenue,2027,", "IS,revenue,2027,1", 1))
        elif change == "a forecast's words":  # the same values, and still not the published file
            file.write_text(file.read_text() + "\n")
        elif change == "no forecast":
            file.unlink()
            said = "data/public/forecasts/hsy_downside.csv: missing"
        elif change == "one more forecast":
            file.with_name("hsy_upside.csv").write_text(file.read_text())
            said = "data/public/forecasts/hsy_upside.csv: not in the index"
        else:
            listed["forecasts"]["hsy_downside"]["checksum"] = "0" * 64
            said = "data/public/forecasts/hsy_downside.csv: CHECKSUMS.json does not give its checksum"
    elif change == "place":  # a cut in a whole line
        extract.write_text(extract.read_text().replace("data/local/", reproduce.CUT, 1))
        said = "is cut where the index does not say so"
    else:
        lines = extract.read_text().splitlines(keepends=True)
        n = next(i for i, line in enumerate(lines) if json.loads(line)["event"] == runlog.STARTED)
        extract.write_text("".join(lines[:n] + lines[n + 1 :]))
        said = "without its started one"
    index.write_text(json.dumps(listed))
    assert reproduce.public_files(copy) == ["data/public/CHECKSUMS.json: not the file this version of the code names"]
    pin(monkeypatch, copy)
    found = reproduce.public_files(copy)
    assert any(said in p for p in found), found


FLR = "docs/committee/flr/2026-11-28"
INCOMPLETE = {
    "no forecasts": (lambda i: i.update(forecasts={}), "it does not name the six forecasts of the case"),
    "one forecast less": (lambda i: i["forecasts"].popitem(), "it does not name the six forecasts of the case"),
    "another run": (lambda i: i["forecasts"]["hsy_downside"].update(approved_run=RUN.rpartition("/")[2]),
                    "its forecasts are not of the runs that the approved headroom compares"),
    "no results": (lambda i: i.update(results={}), "the results of the case, or names others: value dcf"),
    "one result more": (lambda i: i["results"].update({"value comps": i["results"]["value dcf"]}),
                        "names others: value comps"),
    "another entry": (lambda i: i["results"].update({"value dcf": i["results"]["value bridge"]}),
                      "the entry for value dcf is another command's"),
    "another name": (lambda i: i["entries"].update({i["results"]["value dcf"]["entry"]: "value wacc"}),
                     "is a value dcf"),
    "no reports": (lambda i: i.update(reports={}), "it names no report to check"),
    "a report without entries": (lambda i: i["reports"].update({FLR: []}), f"{FLR} needs an entry that is not here"),
    "a report's entry is not here": (lambda i: i["reports"][FLR].append("0" * 64),
                                     f"{FLR} needs an entry that is not here"),
}  # fmt: skip


@pytest.mark.parametrize("what", INCOMPLETE)
def test_the_index_must_name_the_whole_case(copy, index, monkeypatch, what):
    change, said = INCOMPLETE[what]
    change(index)
    (copy / reproduce.INDEX).write_text(json.dumps(index))
    pin(monkeypatch, copy)
    found = reproduce.public_files(copy)
    assert any(p.startswith("data/public/CHECKSUMS.json: ") and said in p for p in found), found


def test_the_code_names_the_manifest_and_the_index(copy, monkeypatch):
    assert set(reproduce.PINS) == {reproduce.MANIFEST, reproduce.INDEX}
    (copy / reproduce.MANIFEST).write_text((copy / reproduce.MANIFEST).read_text() + " ")
    assert reproduce.public_files(copy) == [
        "data/public/hsy/MANIFEST.json: not the file this version of the code names"
    ]
    monkeypatch.chdir(copy)
    report = reproduce.run(copy / "out", lambda argv: pytest.fail("a command ran"), problems_of)
    assert len(report.problems) == 1 and report.checksums == {}


def test_the_one_cut_line_says_where_and_keeps_its_result(index):
    ((entry, places),) = index["cut_lines"].items()
    assert index["entries"][entry] == "treasury table" and places == ["config.argv[4]", "inputs.write.path"]
    (line,) = [e for e in runlog.read_log(ROOT / reproduce.EXTRACT) if e["entry_id"] == entry]
    assert runlog.result_hash(line["result"]) == line["result_sha256"] and runlog.entry_id_of(line) != entry
    citing = [name for name, wanted in index["reports"].items() if entry in wanted and "/deliverables/" in name]
    pins = [u for name in citing for u in json.loads((ROOT / name / "manifest.json").read_text())["entries"]]
    pinned = {u["result_sha256"] for u in pins if u["entry_id"] == entry}
    assert len(citing) == 3 and pinned == {line["result_sha256"]}  # the reports that cite it hold the same hash
    assert release._found((ROOT / reproduce.EXTRACT).read_text(), set()) == []  # no private detail is left


def test_a_cut_line_is_still_held_to_its_result(copy, index):
    extract, ((entry, places),) = copy / reproduce.EXTRACT, index["cut_lines"].items()
    lines = [json.loads(line) for line in extract.read_text().splitlines()]
    (line,) = [e for e in lines if e["entry_id"] == entry]

    def entries(cut):
        extract.write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in lines))
        return reproduce.extract_entries(extract, {entry: cut})

    assert entries(places) == set(index["entries"])
    line["result"]["more"] = 1
    with pytest.raises(ValueError, match="the result of 367792fa4043 no longer matches its hash"):
        entries(places)
    line["result"]["more"] = reproduce.CUT + "table.csv"  # announced or not, nothing may be cut from a result
    line["result_sha256"] = runlog.result_hash(line["result"])
    assert "result.more" in reproduce.cut_places(line)
    with pytest.raises(ValueError, match="is cut where the index does not say so"):
        entries(reproduce.cut_places(line))


def test_nothing_runs_when_a_public_file_is_changed(copy, monkeypatch):
    monkeypatch.chdir(copy)
    (reproduce.CASE / reproduce.HQM).write_bytes(b"other rates")
    asked = []
    report = reproduce.run(copy / "out", asked.append, asked.append)
    assert report.problems == ["data/public/hsy/hqm_24_28.xls: not the file its manifest describes"] and asked == []


def test_a_changed_figure_in_an_approved_line_is_refused(copy):
    extract = copy / reproduce.EXTRACT
    lines = [json.loads(line) for line in extract.read_text().splitlines()]
    e = next(e for e in lines if e["event"] == runlog.FINISHED)
    e["result"]["dcf"]["enterprise_value"] = 1.0
    extract.write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in lines))
    assert any("no longer matches its hash" in p for p in reproduce.public_files(copy))


def test_the_extract_holds_no_entry_with_a_typed_close(index):
    held = {"value comps", "value reverse revenue-growth", "value reverse gross-margin"}
    assert not held & set(index["entries"].values())
    lines = runlog.read_log(ROOT / reproduce.EXTRACT)
    assert not held & {e.get("command") for e in lines}
    assert {e["entry_id"] for e in lines} == set(index["entries"]) and len(index["entries"]) == 22


def test_the_manifest_says_what_was_cut():
    files = json.loads((ROOT / reproduce.MANIFEST).read_text())["files"]
    whole = {n for n, f in files.items() if f["sha256"] == f["original_sha256"]}
    assert whole == {reproduce.FACTS, reproduce.HQM} and all(
        f["cut"].startswith("nothing") for n, f in files.items() if n in whole
    )
    assert all(f["cut"].startswith("only ") for n, f in files.items() if n not in whole)
    listed = json.loads((ROOT / reproduce.CASE / reproduce.SUBMISSIONS).read_text())["filings"]["recent"]
    assert set(listed["form"]) == {"10-K", "10-Q", "10-Q/A"} and len({len(v) for v in listed.values()}) == 1


def test_nothing_can_be_added_to_the_published_extract(copy, monkeypatch):
    monkeypatch.chdir(copy)
    before = reproduce.EXTRACT.read_bytes()
    with pytest.raises(ValueError, match="among the published files"):
        runlog.evidence("credit risk", 47111, date(2026, 11, 28), {}, {}, {"x": 1}, log=reproduce.EXTRACT)
    (copy / "link.jsonl").symlink_to(reproduce.EXTRACT.resolve())
    for path in (copy / "link.jsonl", reproduce.PUBLIC / "new.jsonl", reproduce.CASE / "new.jsonl",
                 reproduce.CASE / "a/b/new.jsonl"):  # fmt: skip
        with pytest.raises(ValueError, match="among the published files"):
            runlog._append(path, {"event": "evidence"})
    runlog._append(copy / "public/data/log.jsonl", {"event": "evidence"})  # not the published folder
    assert not (reproduce.CASE / "a").exists() and len(list(reproduce.CASE.iterdir())) == 5
    assert reproduce.EXTRACT.read_bytes() == before
    assert not [p for p in (copy / reproduce.PUBLIC).iterdir() if p.name.startswith(".")]


@pytest.fixture
def script():
    spec = importlib.util.spec_from_file_location("make_public_case", ROOT / "scripts/make_public_case.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_forecast_is_taken_only_from_the_approved_run_folder(script, tmp_path):
    folder = tmp_path / "20270101T000000.000001Z-0123456789ab"
    folder.mkdir()
    files = {"model.xlsx": "a workbook", "model.manifest.csv": "a manifest", "model.assumptions.csv": "some numbers",
             runrecord.FORECAST: "group,line,fiscal_year,value\nIS,revenue,2026,1.5\n"}  # fmt: skip
    pins = {name: {"file": name, "sha256": hashlib.sha256(text.encode()).hexdigest()} for name, text in files.items()}
    good = {"run_id": folder.name, "publication": "verified", "label": "a scenario in words",
            "workbook": pins["model.xlsx"],
            "manifest": pins["model.manifest.csv"],
            "sidecars": {n: pins[f"model.{n}.csv"] for n in ("assumptions", "forecast")}}  # fmt: skip

    def made(record=good, **changed):
        for name, text in (files | changed).items():
            (folder / name).write_text(text)
        (folder / "model.run.json").write_text(json.dumps(record))
        return script.forecast(tmp_path, folder.name, copied)

    copied = tmp_path / "copied.csv"
    approved = made()
    assert approved["approved_run"] == folder.name and approved["label"] == "a scenario in words"
    assert approved["checksum"] == reproduce.forecast_checksum(folder / runrecord.FORECAST)
    assert copied.read_text() == files[runrecord.FORECAST]
    assert approved["sha256"] == pins[runrecord.FORECAST]["sha256"]
    copied.unlink()
    for name, text in files.items():  # each file that the record names, not the forecast alone
        with pytest.raises(SystemExit, match="not the approved run"):
            made(**{name: f"{text} "})
    for wrong in ({"run_id": "20270101T000000.000002Z-0123456789ab"}, {"publication": "local"}):
        with pytest.raises(SystemExit, match="not the approved run"):
            made(good | wrong)
    assert not copied.exists()  # a refused run is not copied


def test_the_monitors_export_is_copied_as_it_is_or_not_at_all(script, tmp_path, monkeypatch):
    project, out = tmp_path / "project", tmp_path / "out"
    folder, log, pin = export(project)
    monkeypatch.setattr(views, "EXPORT", pin)
    monkeypatch.setitem(powerbi.FOLDERS, "v2", folder.relative_to(project))
    monkeypatch.setattr(runlog, "LOG", log.relative_to(project))
    runlog.evidence("credit metrics", 47111, date(2026, 11, 28), {}, {}, {"another": "line"}, log=log)
    out.mkdir()
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    (folder / ".DS_Store").write_text("the Finder's")  # it neither stops the export nor goes with it
    script.export(project, out)
    copied, line = out / views.FOLDER.name, (out / views.LOG.name).read_text()
    assert {p.name: p.read_bytes() for p in copied.iterdir()} == before
    assert line in log.read_text() and line.count("\n") == 1 and json.loads(line)["entry_id"] == pin.entry_id
    assert views.load(copied, out / views.LOG.name, pin).entry_id == pin.entry_id
    (folder / "dim_issuer.csv").write_text("changed")
    (tmp_path / "again").mkdir()
    with pytest.raises(views.ExportError, match=r"dim_issuer\.csv differs from the manifest"):
        script.export(project, tmp_path / "again")
    assert not list((tmp_path / "again").iterdir())  # a refused export is not copied


@pytest.mark.skipif(not (REAL.exists() and RAW.exists()), reason="the raw files and the run log are local data")
def test_the_public_files_are_made_again_byte_for_byte(script, tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    script.main(ROOT, tmp_path / "public")
    made = {p.relative_to(tmp_path / "public"): p.read_bytes() for p in (tmp_path / "public").rglob("*") if p.is_file()}
    here = {
        p.relative_to(ROOT / reproduce.PUBLIC): p.read_bytes()
        for p in (ROOT / reproduce.PUBLIC).rglob("*")
        if p.is_file()
    }
    for other in ("README.md", "excel_check.json"):  # written by a person, and by `aegis excel check` (D-243)
        here.pop(Path(other))
    assert made.keys() == here.keys()
    assert [str(n) for n in made if made[n] != here[n]] == []
    original = {line: n for n, line in enumerate(REAL.read_text().splitlines())}
    at = [original.get(line) for line in (ROOT / reproduce.EXTRACT).read_text().splitlines()]
    assert at.count(None) == 1 and [n for n in at if n is not None] == sorted(n for n in at if n is not None)


# ---- the canonical form


def test_the_field_that_names_a_run_s_folder_keeps_the_run_only():
    def quarterly(folder):
        result = {"schedule": {"run": {"folder": folder}}}
        return reproduce.canonical("liquidity quarterly", result)["schedule"]["run"]["folder"]

    ran = RUN.rpartition("/")[2]
    assert quarterly(RUN) == quarterly(f"/a folder/with 'spaces'/runs/{ran}") == quarterly(ran) == "run 623c2fe45b7c"
    assert quarterly(RUN.replace("623c", "623d")) != quarterly(RUN)
    text = {"note": f"from the model, {RUN}"}  # any other text keeps all but the run's time
    assert reproduce.canonical("value dcf", text) == {"note": "from the model, outputs/hsy/runs/run 623c2fe45b7c"}


def test_a_run_id_keeps_its_content_part_only():
    ran = RUN.rpartition("/")[2]
    old = {"a": f"modelled, run {ran}", "b": ran, "c": [f"see {ran}/model.run.json"]}
    new = json.loads(json.dumps(old).replace("20261202T210421.356488Z", "20270101T000000.000001Z"))
    assert reproduce.canonical("value dcf", old) == reproduce.canonical("value dcf", new)
    assert reproduce.canonical("value dcf", old) == {"a": "modelled, run run 623c2fe45b7c", "b": "run 623c2fe45b7c",
                                                     "c": ["see run 623c2fe45b7c/model.run.json"]}  # fmt: skip
    other = {"b": ran.replace("623c2fe45b7c", "623c2fe45b7d")}  # another set of assumptions is another result
    assert reproduce.canonical("value dcf", other) != reproduce.canonical("value dcf", {"b": ran})


def test_only_measured_numbers_are_rounded_and_only_named_amounts_to_zero():
    x = {"rate": 0.06577971025464412, "n": 12345678901, "text": "0.06577971025464412", "none": None, "flag": True,
         "tiny": 3.2e-13, "zero": -0.0}  # fmt: skip
    got = reproduce.canonical("value dcf", x)
    assert got == {**x, "rate": 0.06577971025, "tiny": 3.2e-13, "zero": 0.0}
    assert str(got["zero"]) == "0.0" and type(got["n"]) is int and got["flag"] is True
    q = {"compare": {"years": [{"residual": 2.8e-13, "total": 233.07934962717087}]}, "schedule": {"rate": 2.8e-13}}
    assert reproduce.canonical("liquidity quarterly", q) == {
        "compare": {"years": [{"residual": 0.0, "total": 233.0793496}]}, "schedule": {"rate": 2.8e-13}}  # fmt: skip
    q["compare"]["years"][0]["residual"] = 1.1e-9  # a tenth of a cent is an amount again
    assert reproduce.canonical("liquidity quarterly", q)["compare"]["years"][0]["residual"] == 1.1e-9


SAME = [(1.0000000001, 1.0000000002, True), (1.000000001, 1.000000002, False), (1, 1.0, False), ("1", 1, False),
        (None, 0.0, False), (True, 1, False)]  # fmt: skip


@pytest.mark.parametrize(("a", "b", "same"), SAME)
def test_what_counts_as_the_same(a, b, same):
    one, two = (reproduce.canonical("value dcf", {"x": [v]}) for v in (a, b))
    assert (list(reproduce.differences(one, two)) == []) is same
    assert (runlog.result_hash(one) == runlog.result_hash(two)) is same


def test_a_difference_names_the_first_three_fields_with_both_values():
    old, new = ({k: n for k in "abcde"} for n in (1, 2))
    assert reproduce.unlike("a result", old, new | {"e": 1}) == (
        "a result: 4 fields differ: a: 1 approved, 2 rebuilt; b: 1 approved, 2 rebuilt; c: 1 approved, 2 rebuilt"
    )


def test_differences_name_the_place():
    old, new = {"a": [1, {"b": 2.0}], "c": 1, "e": [1]}, {"a": [1, {"b": 3.0}], "d": 1, "e": [1, 2]}
    assert list(reproduce.differences(old, new)) == [
        ("a[1].b", 2.0, 3.0), ("c", 1, "(not there)"), ("d", "(not there)", 1),
        ("e[]", "1 items", "2 items")]  # fmt: skip


def test_the_two_figures_that_older_lines_do_not_hold_are_checked_before_they_are_left_out():
    grid = {"cells": [[{"value": 1.0, "note": ""}]], "refused": []}
    without = {"cells": grid["cells"]}
    new, old = reproduce.canonical("value grid x", {"grid": grid}), {"grid": without}
    assert new == reproduce.canonical("value grid x", old, approved=True) == old
    checks = [{"name": "finance_parts", "status": "pass"}, {"name": "operating_total", "status": "not tagged"}]
    lease = {"fiscal_year": 2025, "finance_in_debt": True, "checks": checks}
    legacy = {k: v for k, v in lease.items() if k != "finance_in_debt"}
    new, old = reproduce.canonical("credit metrics", {"leases": [lease]}), {"leases": [legacy]}
    assert new == reproduce.canonical("credit metrics", old, approved=True) == old
    assert reproduce.canonical("value dcf", {"leases": [lease]}) == {"leases": [lease]}  # only where it is known
    empty = {"cells": [[{"value": None, "note": "no"}]], "refused": []}
    for bad, approved in ((empty, False), ({"cells": empty["cells"]}, True)):
        with pytest.raises(ValueError, match="refused a cell"):
            reproduce.canonical("value grid x", {"grid": bad}, approved)
    failed = {**lease, "checks": [{"name": "finance_parts", "status": "fail"}]}
    grids = [({**grid, "refused": x}, False) for x in ([[1, 2, "no"]], False, None)] + [(without, False), (grid, True)]
    leases = [({**lease, "finance_in_debt": x}, False) for x in (False, 1)]
    leases += [(failed, False), (legacy, False), (lease, True)]
    refused = [("value grid x", {"grid": g}, approved) for g, approved in grids]
    refused += [("credit metrics", {"leases": [row]}, approved) for row, approved in leases]
    for command, bad, approved in refused:  # a new result must have the figure, and an approved line must not
        with pytest.raises(ValueError, match="is there" if approved else "is not what the fields beside it say"):
            reproduce.canonical(command, bad, approved)


# ---- the reports


def test_every_report_needs_a_word_in_the_index(tmp_path, monkeypatch):
    for name in ("a", "b", "c", "d"):
        folder = tmp_path / f"docs/deliverables/x/2026-11-28/{name}"
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text("{}")
    monkeypatch.chdir(tmp_path)
    at = "docs/deliverables/x/2026-11-28/"
    index = {"reports": {f"{at}a": [], f"{at}b": [], f"{at}lost": []},
             "reports_not_checked": {f"{at}c": "a reason", f"{at}held": "a reason"}}  # fmt: skip
    report = reproduce.Report(tmp_path)
    reproduce.check_reports(report, index, lambda f: ["one figure", "another"] if f.name == "b" else [], set())
    assert report.problems == [f"{at}d: CHECKSUMS.json does not say whether it can be checked", f"{at}b: one figure",
                               f"{at}lost: it is not here"]  # fmt: skip
    assert report.reports == {f"{at}a": "0 problems", f"{at}b": "2 problems, the first: one figure",
                              f"{at}lost": "1 problems, the first: it is not here", f"{at}c": "not checked: a reason",
                              f"{at}held": "not in this copy: a reason"}  # fmt: skip


def test_a_changed_opinion_in_a_pack_is_found_with_the_published_lines(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    pack = tmp_path / "pack"
    shutil.copytree(ROOT / "docs/committee/flr/2026-11-28", pack)
    with runlog.held(reproduce.EXTRACT, CUT):
        assert problems_of(pack) == []
        (pack / "treasury.md").write_text((pack / "treasury.md").read_text() + "\nOne more sentence.\n")
        assert problems_of(pack) != []


def test_the_check_of_each_report_reads_the_entries_that_the_index_lists(monkeypatch, index):
    monkeypatch.chdir(ROOT)
    name = "docs/deliverables/hsy/2026-11-28/credit_memo"
    other = {**index, "reports": {name: index["reports"][name][1:]}}
    for listed, said in ((index, []), (other, [f"{name}: its check read 7 entries, not the 6 that the index lists"])):
        report = reproduce.Report(Path("out"))
        with runlog.held(reproduce.EXTRACT, CUT) as asked:
            reproduce.check_reports(report, {**listed, "reports": {name: listed["reports"][name]}}, problems_of, asked)
        assert [p for p in report.problems if p.startswith(name)] == said


def test_only_an_announced_cut_line_is_read_without_its_id(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    (entry,) = CUT
    with pytest.raises(ValueError, match="no longer matches its id"):  # by any other command
        runlog.result_of(entry, reproduce.EXTRACT)
    with runlog.held(reproduce.EXTRACT, CUT):
        assert runlog.result_of(entry, reproduce.EXTRACT)["command"] == "treasury table"
        changed = deepcopy(runlog.result_of(entry, reproduce.EXTRACT))
        changed["result"]["companies"] = []
        with pytest.raises(ValueError, match="the result no longer matches its hash"):
            runlog.checked(changed)
        with pytest.raises(ValueError, match="no longer matches its id"):  # the other lines still need theirs
            runlog.checked({**runlog.result_of("4b865e5b80b3", reproduce.EXTRACT), "as_of": "2026-11-27"})
        shutil.copy(
            reproduce.EXTRACT, tmp_path / "other.jsonl"
        )  # the same line in another log is not the published one
        with pytest.raises(ValueError, match="no longer matches its id"):
            runlog.result_of(entry, tmp_path / "other.jsonl")
    with pytest.raises(ValueError, match="no longer matches its id"):
        runlog.result_of(entry, reproduce.EXTRACT)


def test_a_copy_without_the_decision_log_knows_the_decisions_the_reports_cite(tmp_path, index):
    full = committee.known(ROOT)
    for name in ("docs/LIMITATIONS.md", "configs/assumptions/frozen.csv", str(reproduce.INDEX)):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    known = committee.known(tmp_path)
    assert known.decisions == set(index["decisions"]) and known.limitations == full.limitations
    if (ROOT / "docs/DECISIONS.md").is_file():  # a copy may leave it out
        assert known.decisions < full.decisions
    (tmp_path / "docs/DECISIONS.md").write_text("| D-001 | x |\n")
    assert committee.known(tmp_path).decisions == {"001"}  # the log itself, once it is there
    (tmp_path / "docs/DECISIONS.md").unlink()
    (tmp_path / reproduce.INDEX).unlink()
    with pytest.raises(FileNotFoundError, match="DECISIONS"):
        committee.known(tmp_path)


def test_a_held_log_is_read_once_and_let_go(tmp_path):
    log = tmp_path / "log.jsonl"
    log.write_text('{"event": "evidence", "entry_id": "a"}\n')
    with pytest.raises(RuntimeError), runlog.held(log) as asked:
        log.write_text("")
        assert len(runlog.read_log(log)) == 1 and asked == set()
        raise RuntimeError
    assert runlog.read_log(log) == ()


# ---- the command


def test_the_command_needs_a_clean_clone_and_a_new_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(ROOT)
    ran = []
    monkeypatch.setattr(reproduce, "run", lambda out, command, check: ran.append(out) or reproduce.Report(out))
    for state in ("dirty", "unknown"):
        monkeypatch.setattr(runrecord, "code_version", lambda root=None, state=state: {**CLEAN, "state": state})
        assert cli.main(["reproduce", "--out", str(tmp_path / "out")]) == 1
        assert f"the checkout is {state}" in capsys.readouterr().err
    monkeypatch.setattr(runrecord, "code_version", lambda root=None: dict(CLEAN))
    assert cli.main(["reproduce", "--out", str(tmp_path)]) == 1
    assert "is there already" in capsys.readouterr().err
    monkeypatch.chdir(tmp_path)
    assert cli.main(["reproduce", "--out", "out"]) == 1
    assert "this is not" in capsys.readouterr().err and ran == []


@pytest.mark.parametrize("problems", [[], ["value dcf: 1 fields differ"]])
def test_the_command_exits_with_2_unless_everything_is_the_same(tmp_path, monkeypatch, capsys, problems):
    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(runrecord, "code_version", lambda root=None: dict(CLEAN))

    def run(out, command, check):
        assert command is cli.main and check(Path("docs/deliverables/no/such/report")) != []
        out.mkdir()
        return reproduce.Report(out, problems=list(problems))

    monkeypatch.setattr(reproduce, "run", run)
    assert cli.main(["reproduce", "--out", str(tmp_path / "out")]) == (2 if problems else 0)
    said = capsys.readouterr().out
    assert ("NOT THE SAME: 1 problems" if problems else "The same: 0 problems") in said
    assert json.loads((tmp_path / "out/report.json").read_text())["same"] is not bool(problems)


def test_a_forecast_is_compared_by_its_values(tmp_path):
    rows = [("IS", "revenue", "2026", "12116.144482093376"), ("BS", "check", "2026", "2.4e-13")]
    sums = []
    for n, change in enumerate(({}, {"12116.144482093376": "12116.144482093", "2.4e-13": "0.0"}, {"2026": "2027"},
                                {"12116.144482093376": "12116.1446"}, {"revenue": "net_sales"})):  # fmt: skip
        path = tmp_path / f"{n}.csv"
        with path.open("w", newline="") as fh:
            csv.writer(fh).writerows([runrecord.FORECAST_FIELDS, *([change.get(v, v) for v in r] for r in rows)])
        sums.append(reproduce.forecast_checksum(path))
    assert sums[0] == sums[1] and len(set(sums)) == 4
