"""E4 (M2 increment 6b, D-052; VALIDATION §2-§3; Codex W2-W4): the pinned LibreOffice recalculates the workbook,
and its saved values agree with the engine on every statement, valve, debt-table and bridge line within VALIDATION
§3, dates and flags exactly; and the workbook is healthy after recalculation: no spreadsheet error on any sheet,
the formula cells exactly the manifest, each keeping its formula with a cached result of its type. Since H5 (D-059;
Codex AA3, D-060) the cases include Guohuan's bear, base and bull sets. The checks of the harness itself run without
LibreOffice."""

import csv
import re
import shutil
import zipfile
from datetime import date
from types import SimpleNamespace

import pytest
from excel_eval import serial
from lo_harness import Cached, cached, health, tokens
from model_support import schedule, synthetic_history
from openpyxl import Workbook, load_workbook
from test_export_excel import (
    bridge_auth,
    bridge_set,
    build,
    flags,
    notes,
    reconcile_all,
    reconcile_bridge,
    synthetic_set,
    valve_a,
)
from test_historical_columns import check_history_sheet, tie_out
from test_model_hsy import DRAFTS, hsy, model_nov  # noqa: F401  (fixtures)
from test_workbook_command import command, current, store  # noqa: F401  (store is a fixture)

from aegis import cli
from aegis.export import excel
from aegis.model import assumptions as asm
from aegis.model import engine

HEALTHY = {"errors": [], "not_formulas": [], "unlisted": [], "changed": [], "missing": [], "wrong_type": []}
CASES = ("synthetic", "valve_a", "bridge", "hsy", "hsy_base", "hsy_bear", "hsy_bull")


def case(name: str, request):
    """History, set, schedule and bridge of each case (Codex W3): every branch of the year-end step (valve case A),
    every path of the bridge, Hershey's mechanical set as of 2026-11-28, and the three H5 sets (AA3, D-060)."""
    if name == "synthetic":
        return synthetic_history(), synthetic_set(), schedule(tranches=notes()), None
    if name == "valve_a":
        return (*valve_a(), None)
    if name == "bridge":
        return synthetic_history(), bridge_set(), schedule(tranches=notes()), bridge_auth()
    history, aset, debt, _, auth = request.getfixturevalue("model_nov")
    if name != "hsy":  # hsy_base, hsy_bear or hsy_bull: the set Guohuan made in H5 (D-059)
        aset = asm.load_toml(DRAFTS / f"{name}.toml")
    return history, aset, debt, auth


@pytest.mark.libreoffice
@pytest.mark.parametrize("name", CASES)
def test_libreoffice_reproduces_the_engine_on_every_line(tmp_path, request, libreoffice, name):
    history, aset, debt, auth = case(name, request)
    built, wb = build(tmp_path, history, aset, debt, authorization=auth)
    recalculated = libreoffice.recalculate(built.path)
    assert health(built.manifest, built.path, recalculated) == HEALTHY
    reader, model = cached(recalculated), engine.project(history, aset, debt, authorization=auth)
    reconcile_all(built, wb, model, debt, reader)  # every statement, valve and debt-table line, within §3
    if auth is not None:
        assert reconcile_bridge(wb, model, auth, reader) == len(model.buybacks.index) * len(model.years)
    assert set(flags(built, wb, reader).values()) == {0.0}
    assert (wb["Inputs"]["B5"].value, wb["Inputs"]["B6"].value) == (aset.set_id, aset.status)  # approved or draft
    # The History sheet after the round trip: every value of the history; for Hershey, the 208 printed lines.
    saved = load_workbook(recalculated)
    assert check_history_sheet(saved, history) == len(history.values)
    if name.startswith("hsy"):
        assert tie_out(saved, history) == 208


@pytest.mark.libreoffice
def test_the_published_workbook_is_healthy_after_recalculation(tmp_path, monkeypatch, libreoffice, store, model_nov):  # noqa: F811
    _, _, debt, model, auth = model_nov
    monkeypatch.chdir(tmp_path)
    assert cli.main(command(store)) == 0
    _, run = current(tmp_path / "outputs/hsy")
    with open(run / cli.MANIFEST, newline="") as fh:
        manifest = tuple(excel.FormulaCell(r["sheet"], r["cell"], r["line"], int(r["fiscal_year"]) if r["fiscal_year"]
                                           else None) for r in csv.DictReader(fh))  # fmt: skip
    copy = tmp_path / "check" / cli.WORKBOOK  # recalculated beside a copy, not inside the published run
    copy.parent.mkdir()
    shutil.copy(run / cli.WORKBOOK, copy)
    recalculated = libreoffice.recalculate(copy)
    assert health(manifest, copy, recalculated) == HEALTHY
    built, wb, reader = SimpleNamespace(manifest=manifest), load_workbook(copy), cached(recalculated)
    reconcile_all(built, wb, model, debt, reader)
    reconcile_bridge(wb, model, auth, reader)
    assert set(flags(built, wb, reader).values()) == {0.0}


def test_only_number_spellings_and_single_cell_ranges_are_made_equal():
    # Codex W2: the two rewrites LibreOffice makes, and nothing else.
    assert tokens("=IF(Inputs!D24>1E-06,1,0)") == tokens("=IF(Inputs!D24>0.000001,1,0)")
    assert tokens("=MIN(D73,MAX(0,D39-SUM(D72:D72)))") == tokens("=MIN(D73,MAX(0,D39-SUM(D72)))")
    assert tokens("=SUM(BS!C2:C2)") == tokens("=SUM(BS!C2)")
    for ours, theirs in (("=A1*$C$11", "=A1*C11"), ("=SUM(D72:D73)", "=SUM(D72)"), ("=IS!C2", "=BS!C2"),
                         ("=MIN(A1,2)", "=MAX(A1,2)"), ("=A1>1E-06", "=A1>1E-05"), ("=A1+B1", "=A1-B1")):  # fmt: skip
        assert tokens(ours) != tokens(theirs), (ours, theirs)


def test_health_finds_each_kind_of_problem(tmp_path):
    # Without LibreOffice: the builder's own file has no cached values, so every formula is missing one; then a
    # formula typed over, a formula added, a reference changed and an error value are each found.
    built, _ = build(tmp_path, synthetic_history(), synthetic_set(), schedule(tranches=notes()))
    found = health(built.manifest, built.path, built.path)
    assert len(found["missing"]) == len(built.manifest) and found["changed"] == found["errors"] == []
    wb = load_workbook(built.path)
    first, second = built.manifest[0], built.manifest[1]
    wb[first.sheet][first.cell] = 1.0
    wb[second.sheet][second.cell] = wb[second.sheet][second.cell].value.replace("Inputs!", "BS!", 1) + "+0"
    wb["Inputs"]["Z99"] = "=1+1"
    wb["Checks"]["Z99"] = "#DIV/0!"
    wb.save(tmp_path / "doctored.xlsx")
    found = health(built.manifest, built.path, tmp_path / "doctored.xlsx")
    assert found["not_formulas"] == [(first.sheet, first.cell)]
    assert found["unlisted"] == [("Inputs", "Z99")]
    assert [c[:2] for c in found["changed"]] == [(second.sheet, second.cell)]
    assert found["errors"] == [("Checks", "Z99", "#DIV/0!")]


@pytest.mark.libreoffice
def test_health_refuses_a_cached_result_of_the_wrong_type(tmp_path, libreoffice):
    # A formula whose saved result is text (planted in the recalculated file's XML) is found.
    built, wb = build(tmp_path, synthetic_history(), synthetic_set(), schedule(tranches=notes()))
    recalculated = libreoffice.recalculate(built.path)
    cell = next(m.cell for m in built.manifest if (m.sheet, m.line, m.fiscal_year) == ("IS", "revenue", 2025))
    part = f"xl/worksheets/sheet{wb.sheetnames.index('IS') + 1}.xml"
    with zipfile.ZipFile(recalculated) as z:
        parts = {name: z.read(name) for name in z.namelist()}
    xml = parts[part].decode()
    found = re.search(rf'<c r="{cell}"([^>]*)>(<f[^>]*>.*?</f>)<v>[^<]*</v></c>', xml)
    attrs = re.sub(r'\s+t="[^"]*"', "", found.group(1))
    parts[part] = xml.replace(found.group(0), f'<c r="{cell}"{attrs} t="str">{found.group(2)}<v>text</v></c>').encode()
    planted = tmp_path / "planted.xlsx"
    with zipfile.ZipFile(planted, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    assert health(built.manifest, built.path, recalculated) == HEALTHY
    assert health(built.manifest, built.path, planted)["wrong_type"] == [("IS", cell, "text")]


def test_cached_values_read_as_the_evaluator_gives_them():
    wb = Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["A2"], ws["A3"], ws["A4"] = 2, 2.5, date(2025, 2, 28), "text"
    reader = Cached(wb)
    assert (reader.value("S", "A1"), reader.value("S", "A2"), reader.value("S", "A3")) == (
        2.0,
        2.5,
        serial(date(2025, 2, 28)),
    )
    for cell in ("A4", "A5"):  # text, and no value at all
        with pytest.raises(ValueError, match="no cached number"):
            reader.value("S", cell)
