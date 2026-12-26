"""The native Excel check (E5; M6 increment 6, D-243): `aegis excel prepare` and `aegis excel check` on Hershey's base
case. Files as Excel would save them are made here by a stand-in (tests/excel_like.py), so these tests show that a wrong
file is refused. What Excel itself stored is in data/public/excel_check.json."""

import csv
import json
import shutil
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import excel_like
import pandas as pd
import pytest
from openpyxl import load_workbook
from test_model_hsy import DRAFTS
from test_workbook_command import command, current, sha256, store  # noqa: F401  (store is a fixture)

from aegis import cli, runrecord
from aegis.export import excel, native, recalc

BASE = ["--assumptions", str(DRAFTS / "hsy_base.toml")]
CLEAN = {"state": "clean", "commit": "a" * 40, "dirty_paths": []}
CELL = "Inputs!D50"  # revenue growth, FY2026
SHOWN = {"opened": ["12,116.1", "1,723.3", "2,046.5", "13,908.4", "13,908.4", "151.3", "0"],
         "changed": ["12,277.2", "1,750.7", "2,079.9", "13,956.1", "13,956.1", "259.2", "0"]}  # fmt: skip


def rows(path: Path) -> list[dict]:
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh))


def prepare(store, root: Path, out: Path, *extra: str) -> int:  # noqa: F811
    return cli.main(["excel", "prepare", *command(store)[1:], *(extra or BASE), "--run-root", str(root),
                     "--out", str(out)])  # fmt: skip


@pytest.fixture(scope="module")
def ready(store, tmp_path_factory) -> SimpleNamespace:  # noqa: F811
    """The base case published, the check prepared, and a time after that at which Excel could have saved."""
    root, out = tmp_path_factory.mktemp("run") / "hsy", tmp_path_factory.mktemp("check") / "excel"
    with pytest.MonkeyPatch.context() as m:
        m.setattr(runrecord, "code_version", lambda root=None: dict(CLEAN))
        assert cli.main([*command(store), *BASE, "--out", str(root)]) == 0
        assert prepare(store, root, out) == 0
    expected = json.loads((out / native.EXPECTED).read_text())
    later = datetime.fromisoformat(expected["prepared_at"]) + timedelta(minutes=5)
    return SimpleNamespace(root=root, out=out, expected=expected, at=f"{later:%Y-%m-%dT%H:%M:%SZ}",
                           run=current(root)[1])  # fmt: skip


def grow(wb, value: float = 0.05) -> None:
    wb["Inputs"]["D50"].value = value


@pytest.fixture(scope="module")
def saved(ready, tmp_path_factory) -> Path:
    """The folder after both files were saved as asked."""
    folder = tmp_path_factory.mktemp("saved") / "excel"
    shutil.copytree(ready.out, folder)
    excel_like.save(folder / native.OPENED, ready.at)
    excel_like.save(folder / native.CHANGED, ready.at, edit=grow)
    return folder


@pytest.fixture
def folder(saved, tmp_path) -> Path:
    return Path(shutil.copytree(saved, tmp_path / "excel"))


@pytest.fixture
def no_libreoffice(monkeypatch, tmp_path):
    monkeypatch.setenv(recalc.SOFFICE, str(tmp_path / "no-such-soffice"))


def test_prepare_copies_the_workbook_and_writes_down_what_must_come_out(ready):
    e, record = ready.expected, json.loads((ready.run / cli.RUN_RECORD).read_text())
    assert {sha256(ready.out / f) for f in native.FILES.values()} == {record["workbook"]["sha256"]}
    before = load_workbook(ready.run / cli.WORKBOOK)["Inputs"]["D50"].value
    assert e["change"] == {"input": "revenue_growth", "fiscal_year": 2026, "cell": CELL, "from": before, "to": 0.05}
    assert {name: [r[name] for r in e["look"]] for name in SHOWN} == SHOWN
    engine = {name: {(g, line, y): float(v) for g, line, y, v in found if v != ""}
              for name, found in e["engine"].items()}  # fmt: skip
    published = {(r["group"], r["line"], int(r["fiscal_year"])): float(r["value"])
                 for r in rows(ready.run / runrecord.FORECAST) if r["value"] and r["group"] != "DEBT"}  # fmt: skip
    assert engine["opened"] == published  # each of them is a cell of the workbook; the debt table is not compared
    base = next(h["value"] for h in record["inputs"]["history"] if (h["line"], h["fiscal_year"]) == ("revenue", 2025))
    assert engine["changed"][("IS", "revenue", 2026)] == pytest.approx(base + 0.05 * base, rel=1e-15)  # by hand


def test_a_change_in_a_later_year_is_made_in_that_year_only(store, ready, tmp_path):  # noqa: F811
    assert prepare(store, ready.root, tmp_path / "new", *BASE, "--change", "gross_margin:2028=0.4") == 0
    e = json.loads((tmp_path / "new" / native.EXPECTED).read_text())
    old, new = ({(line, y): float(v) for g, line, y, v in e["engine"][n] if g == "IS"} for n in ("opened", "changed"))
    assert (e["change"]["cell"], e["change"]["from"]) == ("Inputs!F37", pytest.approx(0.4187721047596701))
    moved = {y for (line, y) in old if old[(line, y)] != new[(line, y)] and line == "gross_profit"}
    assert moved == {2028} and new[("gross_profit", 2028)] == pytest.approx(0.4 * old[("revenue", 2028)], rel=1e-15)


def test_files_saved_as_asked_are_the_engines_and_the_record_names_nobody(ready, folder, no_libreoffice, capsys):
    """452 cells are the engine's. Without LibreOffice nothing holds the other formula cells, so this is no pass."""
    argv = ["excel", "check", "--folder", str(folder), "--record", str(folder / "record.json")]
    assert cli.main(argv) == 1
    said, first = capsys.readouterr().out, (folder / "record.json").read_text()
    assert "typed: Inputs!D50 from 0.03622542047991609 to 0.05" in said and said.count("452 cells") == 2
    assert "not compared with LibreOffice" in said and "native Excel check: incomplete, 0 problems" in said
    record = json.loads(first)
    assert (record["status"], record["problems"]) == (native.INCOMPLETE, [])
    assert set(record["files"]) == set(native.FILES)
    for f in record["files"].values():
        assert f["engine"]["compared"] == 452 and f["formulas"] == 4411 and 0 < f["engine"]["largest_difference"] < 1e-9
    assert [r["changed"] for r in record["look"]] == SHOWN["changed"]
    assert [r["number_format"] for r in record["look"]] == [excel.AMOUNT] * 6 + ["0"]
    assert record["engine_checksum"] == {n: native.checksum(v) for n, v in ready.expected["engine"].items()}
    assert record["engine_checksum"]["changed"] != record["engine_checksum"]["opened"]
    assert excel_like.ACCOUNT not in first + said and str(folder) not in first  # Excel writes the name into each file
    assert cli.main(argv) == 1 and (folder / "record.json").read_text() == first


SAVED, RECORD = Path("outputs/excel_check"), Path("data/public/excel_check.json")


@pytest.mark.libreoffice
@pytest.mark.skipif(not (SAVED / native.EXPECTED).is_file(), reason="the files Excel saved are on one computer only")
def test_the_files_that_excel_saved_give_the_logged_record_again(libreoffice, tmp_path):
    """The saved files hold the account's name, so they are not in git; the record that is in git was made from them."""
    assert cli.main(["excel", "check", "--folder", str(SAVED), "--record", str(tmp_path / "again.json")]) == 0
    assert (tmp_path / "again.json").read_text() == RECORD.read_text()


def pixels(x: object, number_format: str) -> int:
    """About how wide Excel draws a number or a date in its standard font (Calibri 11: 7 pixels for a digit)."""
    if isinstance(x, datetime):
        text = f"{x:%Y-%m-%d}"
    elif number_format.endswith("%"):
        text = f"{x:.3%}"
    else:
        places = len(number_format.partition(";")[0].partition(".")[2])
        text = f"{x:,.{places}f}" if number_format.startswith("#,##0") else f"{x:.{places}f}"
    return sum(7 if c.isdigit() else 10 if c == "%" else 5 for c in text) + 5


def test_every_number_and_date_fits_its_column(saved):
    """In a column that is too narrow Excel shows ### (found by looking at the sheets, D-243)."""
    wb, narrow, seen = load_workbook(saved / native.CHANGED, data_only=True), [], 0
    for ws in wb.worksheets:
        widths = {n: d.width for d in ws.column_dimensions.values() for n in range(d.min, d.max + 1)}
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, int | float | datetime) and c.number_format != "General":
                    seen += 1
                    if pixels(c.value, c.number_format) > 7 * widths.get(c.column, 8.43) + 5:  # Excel's own width
                        narrow.append(f"{ws.title}!{c.coordinate}")
    assert narrow == [] and seen > 4411


def late(minutes: int, ready) -> str:
    return f"{datetime.fromisoformat(ready.expected['prepared_at']) + timedelta(minutes=minutes):%Y-%m-%dT%H:%M:%SZ}"


def paste_value(wb) -> None:
    grow(wb)
    wb["IS"]["D9"].value = 2512.3


def second_input(wb) -> None:
    grow(wb)
    wb["Inputs"]["E37"].value = 0.42


def stray(wb) -> None:
    grow(wb)
    wb["CF"]["J3"].value = "a note"


def in_format(sheet: str, cell: str, number_format: str, change=lambda wb: None):
    def edit(wb) -> None:
        change(wb)
        wb[sheet][cell].number_format = number_format

    return edit


PLANTED = {  # which file, how it is saved, and what must be said
    "another program": ("opened", {"application": "LibreOffice/26.8.3.1"}, "not by Excel"),
    "openpyxl": ("opened", {"application": "Microsoft Excel Compatible / Openpyxl 3.1.5", "version": "3.1"},
                 "not by Excel"),
    "no version of Excel": ("opened", {"version": "3.1"}, "not by Excel"),
    "saved too early": ("opened", {"minutes": -1}, "before the expected values were written"),
    "a change in the first file": ("opened", {"edit": grow}, "expected: nothing"),
    "no change in the second": ("changed", {"edit": None}, f"typed: nothing; expected: {{'{CELL}': 0.05}}"),
    "another value": ("changed", {"edit": lambda wb: grow(wb, 0.5)}, f"'to': 0.5}}]; expected: {{'{CELL}': 0.05}}"),
    "almost the value": ("changed", {"edit": lambda wb: grow(wb, 0.0500001)}, "'to': 0.0500001}]; expected:"),
    "a second input": ("changed", {"edit": second_input}, "Inputs!E37"),
    "a stray cell": ("changed", {"edit": stray}, "CF!J3"),
    "a value over a formula": ("changed", {"edit": paste_value}, "not_formulas: ('IS', 'D9')"),
    "a listed cell shown otherwise": ("opened", {"edit": in_format("IS", "D17", "#,##0")},
                                      "another number format: IS!D17 (#,##0), 1 in all"),
    "the input shown otherwise": ("changed", {"edit": in_format("Inputs", "D50", "0", grow)},
                                  "another number format: Inputs!D50 (0), 1 in all"),
    "a wrong amount": ("opened", {"stored": {("BS", "E7"): "4004.72"}}, "BS!E7 (ppe_net FY2027): the engine has"),
    "a listed cell": ("opened", {"stored": {("IS", "D17"): "1724.0"}}, "IS!D17 shows 1,724.0, the list says 1,723.3"),
    "no value": ("opened", {"stored": {("CF", "F14"): None}}, "CF!F14 (cfo FY2028): the engine has"),
    "a raised flag": ("opened", {"stored": {("Inputs", "B16"): "1"}}, "Inputs!B16 shows 1, the list says 0"),
}  # fmt: skip


@pytest.mark.parametrize("name", PLANTED)
def test_a_file_that_was_not_saved_as_asked_is_refused(ready, folder, no_libreoffice, capsys, name):
    which, how, said = PLANTED[name]
    how = {"edit": grow if which == "changed" else None} | how
    path = Path(shutil.copyfile(ready.out / native.FILES[which], folder / native.FILES[which]))
    excel_like.save(path, late(how.pop("minutes", 5), ready), **how)
    assert cli.main(["excel", "check", "--folder", str(folder)]) == 2
    out = capsys.readouterr().out
    problems = [line for line in out.splitlines() if line.startswith("PROBLEM ")]
    assert problems and all(p.startswith(f"PROBLEM {native.FILES[which]}: ") for p in problems)
    assert any(said in p for p in problems), problems
    assert "native Excel check: failed" in out


def test_true_in_place_of_the_number_1_is_a_change(ready):
    old, new = (load_workbook(ready.run / cli.WORKBOOK) for _ in range(2))
    assert native.typed_changes(old, new) == []
    cell = native.input_cell(new["Inputs"], "refinance_share", 2026)
    new["Inputs"][cell].value = True
    (found,) = native.typed_changes(old, new)
    assert (found["cell"], found["from"], found["to"] is True) == (f"Inputs!{cell}", 1, True)


def test_a_file_that_excel_did_not_calculate_again_is_refused(ready, folder, no_libreoffice, capsys):
    """The change is there, but every stored value is still the one from before it."""
    old = excel_like.Evaluator(load_workbook(ready.run / cli.WORKBOOK))
    cells = [(r["sheet"], r["cell"]) for r in rows(ready.run / cli.MANIFEST)]
    path = Path(shutil.copyfile(ready.out / native.CHANGED, folder / native.CHANGED))
    excel_like.save(path, ready.at, edit=grow, stored={c: repr(old.value(*c)) for c in cells})
    assert cli.main(["excel", "check", "--folder", str(folder)]) == 2
    out = capsys.readouterr().out
    assert "more cells that are not the engine's" in out and "IS!D2 shows 12,116.1, the list says 12,277.2" in out


def test_files_that_were_not_saved_or_are_of_another_run_are_refused(ready, folder, no_libreoffice, capsys):
    shutil.copyfile(ready.out / native.OPENED, folder / native.OPENED)
    assert cli.main(["excel", "check", "--folder", str(folder)]) == 2
    assert f"PROBLEM {native.OPENED}: it was not saved in Excel yet" in capsys.readouterr().out
    assert cli.main(["excel", "check", "--folder", str(folder / "nowhere")]) == 1


WRITTEN_AGAIN = {  # what is changed in the list, its new value, and what must be said
    "another workbook": (("workbook_sha256",), "0" * 64, "does not hold the workbook"),
    "another run": (("run_id",), "20261202T210421.356488Z-000000000000", "does not hold the name, company and date"),
    "another engine value": (("engine", "opened", 0, 3), "12116.2", "does not hold the engine's values"),
    "no engine values": (("engine", "opened"), [], "does not hold the engine's values"),
    "another line with the change": (("engine", "changed", 0, 1), "sales", "does not hold the lines and years"),
    "another cell to change": (("change", "cell"), "Inputs!D51", "does not hold the input to change"),
    "another value before": (("change", "from"), 0.01, "does not hold the input to change"),
    "an input that is not there": (("change", "input"), "sales_growth", "has no input 'sales_growth' in FY2026"),
    "nothing to read": (("look",), [], "does not hold the cells to read"),
    "another text to read": (("look", 2, "changed"), "2,079.8", "does not hold the cells to read"),
}


@pytest.mark.parametrize("name", WRITTEN_AGAIN)
def test_a_list_that_was_written_again_is_refused(folder, no_libreoffice, capsys, name):
    """The files are as asked. The list is worked out again from the run, so another one is not taken (Codex BBC2)."""
    (*way, last), value, said = WRITTEN_AGAIN[name]
    expected = json.loads((folder / native.EXPECTED).read_text())
    at = expected
    for step in way:
        at = at[step]
    at[last] = value
    (folder / native.EXPECTED).write_text(json.dumps(expected))
    assert cli.main(["excel", "check", "--folder", str(folder)]) == 1
    assert said in capsys.readouterr().err


def test_what_the_engine_gives_with_the_change_must_be_what_excel_stored(folder, no_libreoffice, capsys):
    expected = json.loads((folder / native.EXPECTED).read_text())
    row = next(r for r in expected["engine"]["changed"] if r[:3] == ["BS", "ppe_net", 2027])
    row[3] = repr(float(row[3]) + 0.001)
    (folder / native.EXPECTED).write_text(json.dumps(expected))
    assert cli.main(["excel", "check", "--folder", str(folder)]) == 2
    assert f"PROBLEM {native.CHANGED}: BS!E7 (ppe_net FY2027): the engine has" in capsys.readouterr().out


def test_what_nothing_is_compared_with_is_not_in_the_record(ready):
    """A list may hold the engine's debt table too, as the one of 2026-12-25 does. No cell is compared with it, so it is
    left out, and a wrong figure in it cannot look checked (Codex BBD1)."""
    run, debt = native.published(ready.run), ["DEBT", "a bond.opening", 2026, "1.0"]
    assert {r[0] for r in run.forecast} == {"IS", "BS", "CF", "VALVE", "DEBT"}
    longer = ready.expected | {"engine": {n: [*rows, debt] for n, rows in ready.expected["engine"].items()}}
    assert native.trusted_list(longer, run) == (ready.expected["look"], ready.expected["engine"])


@pytest.mark.parametrize(("extra", "said"), [
    (["--change", "revenue_growth=0.05"], "write a change as input:year=value"),
    (["--change", "sales_growth:2026=0.05"], "no input 'sales_growth' in FY2026"),
    (["--change", "revenue_growth:2031=0.05"], "no input 'revenue_growth' in FY2031"),
    (["--change", "refinance_share:2026=1"], "refinance_share FY2026 is 1 already"),
    (["--change", "gross_margin:2026=1.2"], "gross_margin"),  # outside the input's bounds
])  # fmt: skip
def test_prepare_refuses_a_change_that_cannot_be_made(store, ready, tmp_path, capsys, extra, said):  # noqa: F811
    assert prepare(store, ready.root, tmp_path / "new", *BASE, *extra) == 1
    assert said in capsys.readouterr().err and not (tmp_path / "new").exists()


def test_prepare_refuses_another_set_a_changed_workbook_and_a_folder_that_is_there(store, ready, tmp_path, capsys):  # noqa: F811
    assert prepare(store, ready.root, ready.out) == 1
    assert "is there already" in capsys.readouterr().err
    bear = ["--assumptions", str(DRAFTS / "hsy_bear.toml")]
    assert prepare(store, ready.root, tmp_path / "new", *bear) == 1
    assert "was not made from these inputs" in capsys.readouterr().err
    root = Path(shutil.copytree(ready.root, tmp_path / "hsy"))
    with (current(root)[1] / cli.WORKBOOK).open("ab") as fh:
        fh.write(b" ")
    assert prepare(store, root, tmp_path / "new") == 1
    assert "not the file its run record describes" in capsys.readouterr().err and not (tmp_path / "new").exists()


def test_prepare_refuses_a_set_that_raises_a_flag(ready, tmp_path):
    aset = cli.assumptions.load_toml(DRAFTS / "hsy_base.toml")
    record = json.loads((ready.run / cli.RUN_RECORD).read_text())
    result = SimpleNamespace(input_hash=record["input_hash"], years=tuple(range(2026, 2031)),
                             checks=pd.DataFrame({"status": ["pass", "fail"]}))  # fmt: skip
    with pytest.raises(ValueError, match="checks do not all pass for the set as opened"):
        native.prepare(ready.run, aset, lambda _: result, native.Change("revenue_growth", 2026, 0.05), tmp_path / "new")


def test_prepare_refuses_a_run_that_the_engine_does_not_give_again(store, ready, tmp_path, monkeypatch, capsys):  # noqa: F811
    def other(model) -> list[tuple]:
        first, *rest = runrecord.forecast_rows(model)
        return [(*first[:3], repr(float(first[3]) + 0.001)), *rest]

    monkeypatch.setattr(native, "forecast_rows", other)
    assert prepare(store, ready.root, tmp_path / "new") == 1
    assert "the engine gives other values today than in run" in capsys.readouterr().err
    assert not (tmp_path / "new").exists()


def test_a_cell_to_read_must_show_an_amount(ready):
    run = native.published(ready.run)
    assert native.reading_list(run, ready.expected["engine"]) == ready.expected["look"]
    wb = load_workbook(ready.run / cli.WORKBOOK)
    wb["BS"]["H2"].number_format = "0.00"
    with pytest.raises(ValueError, match=r"BS!H2 has the number format 0\.00, not that of an amount"):
        native.reading_list(replace(run, workbook=wb), ready.expected["engine"])


def test_a_number_that_the_screen_could_round_either_way_is_not_asked_for():
    assert native.shown(1723.3496) == "1,723.3" and native.shown(-7042.24) == "-7,042.2"
    with pytest.raises(ValueError, match="too near a rounding step"):
        native.shown(1723.35)


@pytest.mark.libreoffice
def test_every_formula_cell_is_also_compared_with_libreoffice(ready, folder, libreoffice, capsys):
    argv = ["excel", "check", "--folder", str(folder), "--record", str(folder / "record.json")]
    assert cli.main(argv) == 0 and "native Excel check: passed, 0 problems" in capsys.readouterr().out
    record = json.loads((folder / "record.json").read_text())
    files = record["files"]
    assert record["status"] == native.PASSED and set(files) == set(native.FILES)
    assert [f["libreoffice"]["compared"] for f in files.values()] == [4411, 4411]
    assert all(f["libreoffice"]["largest_difference"] < 1e-9 for f in files.values())
    debt = {r["line"]: r["cell"] for r in rows(ready.run / cli.MANIFEST) if r["sheet"] == "Debt"}
    coupon, maturity = (next(c for line, c in debt.items() if line.endswith(end)) for end in (":coupon", ":maturity"))
    path = Path(shutil.copyfile(ready.out / native.OPENED, folder / native.OPENED))
    excel_like.save(path, ready.at, stored={("Debt", coupon): "0.034456487", ("Debt", maturity): "48000"})
    assert cli.main(argv) == 2  # neither cell is one that the engine publishes
    out = capsys.readouterr().out
    assert out.count("not LibreOffice's value") == 2 and f"Debt!{coupon}" in out and f"Debt!{maturity}" in out
