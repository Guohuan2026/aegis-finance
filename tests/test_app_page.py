"""Slice 8b and M6 increment 4: the Streamlit page (D-173, D-240, D-241), run headless with AppTest on Hershey's public
case and on synthetic exports of the monitor, tampered files included. Page tests skip where the optional `app` extra
is not installed; the checks that the core never needs Streamlit and that the page stays local always run."""

from __future__ import annotations

import io
import json
import re
import shutil
import tomllib
from functools import partial
from pathlib import Path

import pytest

from aegis import reproduce
from aegis.app import case, views
from tests.test_app_views import _append, export, relog, remanifest

PAGE = "src/aegis/app/page.py"
MONITOR = ["Watchlist", "Issuer", "Simulated book", "Data quality"]


@pytest.fixture
def page(monkeypatch):
    app_test = pytest.importorskip("streamlit.testing.v1").AppTest

    def run(folder=None, log=None, pin=None, root=None):
        if folder is not None:
            monkeypatch.setattr(views, "FOLDER", folder)
            monkeypatch.setattr(views, "EXPORT", pin)
            monkeypatch.setattr(views, "LOG", log)
        if root is not None:
            monkeypatch.setattr(case, "load", partial(case.load, root))
        return app_test.from_file(str(Path(PAGE).resolve()), default_timeout=60).run()

    return run


def frames(at) -> list:
    return [d.value for d in at.dataframe]


def monitor_frames(at) -> list:
    return [d.value for tab in at.tabs[1:] for d in tab.dataframe]


# ---- the Hershey tab


def records(frame) -> list[dict]:
    return frame.value.to_dict("records")


def drawn(at) -> list[tuple[list[str], list[dict]]]:
    """Each chart of the first tab: the names in the order of their colours, and its points."""
    ipc = pytest.importorskip("pyarrow.ipc")
    out = []
    for chart in at.tabs[0].get("vega_lite_chart"):
        encoding = json.loads(chart.proto.spec)["encoding"]
        names = encoding["color"]["scale"]["domain"]
        assert encoding["y"]["scale"] == {"zero": True}  # an axis cut off below would make a change look larger
        assert bool(encoding["color"]["legend"]) == (len(names) > 1)
        out.append((names, ipc.open_stream(io.BytesIO(chart.proto.data.data)).read_all().to_pylist()))
    return out


def right(frame) -> list[str]:
    """The columns of a table that stand to the right."""
    return [k for k, v in json.loads(frame.proto.columns).items() if v.get("alignment") == "right"]


def test_the_page_opens_on_hersheys_case(page):
    at, c = page(), case.load()
    assert not at.exception and not at.error
    assert at.title[0].value == "Aegis Finance" and [t.label for t in at.tabs] == ["Hershey case", *MONITOR]
    tab = at.tabs[0]  # the tab a visitor sees first
    assert tab.header[0].value == "The Hershey Company: value, cash and credit"
    five = [(m.label.replace("\\$", "$"), m.value) for m in tab.metric][:5]
    assert five == [(h["label"], h["value"]) for h in c["headline"]]
    assert [w.value for w in tab.warning] == ["\n\n".join(case.LABELS), case.UNVALIDATED]  # its own labels, no others
    said = [x.value.replace("\\$", "$") for x in tab.caption]
    assert said[0] == "Data as of 2026-11-28. Figures as approved."
    assert said[1:6] == [h["note"] for h in c["headline"]] and case.REVOLVER in said
    assert any("25 valuations around the base case, all at 2026-09-27 and" in m.value for m in tab.markdown)
    assert at.button_group[0].value == "Base" and at.button_group[0].options == [s["name"] for s in c["scenarios"]]
    assert records(tab.dataframe[4]) == c["credit"] and records(tab.dataframe[5]) == c["sources"]


def test_each_scenario_is_looked_up(page):
    at, c = page(), case.load()
    for s in c["scenarios"]:
        at.button_group[0].set_value(s["name"]).run()
        tab = at.tabs[0]
        assert not at.exception and not at.error
        assert [m.value for m in tab.markdown if s["about"] in m.value.replace("\\$", "$")] == [
            f"**{s['name']}.** {s['about']}"]  # fmt: skip
        assert case.UNVALIDATED in [w.value for w in tab.warning]  # beside the control, whichever is picked
        assert records(tab.dataframe[0]) == s["measures"] and records(tab.dataframe[1]) == s["forecast"]
        others = [] if s["name"] == "Base" else [s["name"], "Change"]
        assert right(tab.dataframe[0]) == ["Base", *others]  # figures to the right, words to the left
        assert right(tab.dataframe[1]) == [k for k in s["forecast"][0] if k != "$ millions"]
        charts = drawn(at)
        assert len(charts) == len(s["charts"]) == 3
        for (names, points), rows in zip(charts, s["charts"].values(), strict=True):
            assert names == [k for k in rows[0] if k != "Year"] and names[0] == "Base"
            assert points == [{"Year": r["Year"], "Case": n, "Value": r[n]} for r in rows for n in names]
        same = sum(all(r["Base"] == r[s["name"]] for r in rows) for rows in s["charts"].values())
        assert [x.value for x in tab.caption].count("The same as in the base case.") == same * (s["name"] != "Base")


def test_the_sliders_look_up_a_grid(page):
    at, c = page(), case.load()
    assert [(m.value, m.delta) for m in at.tabs[0].metric][5:] == [("$174.58", "the base case")] * 2
    for n, g in enumerate(c["grids"]):
        for i, j in ((0, 0), (0, 4), (4, 1), (2, 3)):
            at.select_slider(key=f"row {n}").set_value(g["rows"][i])
            at.select_slider(key=f"col {n}").set_value(g["cols"][j]).run()
            cell = g["cells"][i][j]
            assert (at.tabs[0].metric[5 + n].value, at.tabs[0].metric[5 + n].delta) == (cell["value"], cell["change"])
        whole = records(at.tabs[0].dataframe[2 + n])  # and all of it stands below
        assert [list(r.values()) for r in whole] == [
            [at_, *(v["value"] for v in line)] for at_, line in zip(g["rows"], g["cells"], strict=True)]  # fmt: skip
        assert list(whole[0]) == [f"{g['row']} ↓ {g['col']} →", *g["cols"]]
        assert right(at.tabs[0].dataframe[2 + n]) == g["cols"]
    assert not at.exception and not at.error


def test_no_pair_of_dollar_signs_can_turn_into_a_formula(page):
    at = page()
    at.button_group[0].set_value("Downside").run()
    texts = [x.value for kind in (at.markdown, at.caption, at.warning, at.header, at.subheader) for x in kind]
    texts += [m.label for m in at.metric]
    assert sum("\\$" in t for t in texts) >= 5
    assert [t for t in texts if len(re.findall(r"(?<!\\)\$", t)) > 1] == []


@pytest.fixture
def broken_case(tmp_path):
    shutil.copytree(reproduce.PUBLIC, tmp_path / reproduce.PUBLIC)
    (tmp_path / reproduce.FORECASTS / "hsy_downside.csv").write_text("changed")
    return tmp_path


def test_a_changed_case_shows_only_an_error_and_the_monitor_still_works(broken_case, page):
    at = page(root=broken_case)
    assert not at.exception
    assert [e.value for e in at.error] == [
        "The Hershey case cannot be shown: data/public/forecasts/hsy_downside.csv: not the approved run's file"
    ]
    first = at.tabs[0]
    assert len(first.error) == 1 and not first.dataframe and not first.metric and not first.warning
    assert not first.header and not first.get("vega_lite_chart") and not at.button_group and not at.select_slider
    assert len(monitor_frames(at)[0]) == 47 and all(tab.warning for tab in at.tabs[1:])


# ---- the monitor's tabs


def test_the_page_shows_every_view_with_the_labels(tmp_path, page):
    folder, log, pin = export(tmp_path)
    at = page(folder, log, pin)
    assert not at.exception and not at.error
    labels = "\n\n".join(views.banner(views.load(folder, log, pin)))
    assert [[w.value for w in tab.warning] for tab in at.tabs[1:]] == [[labels]] * 4  # on every view of the monitor
    assert [t.label for t in at.tabs][1:] == MONITOR
    metrics = {m.label: m.value for m in at.metric}
    assert {s: metrics[s] for s in ("on", "indeterminate", "off", "not assessed")} == {
        "on": "1", "indeterminate": "1", "off": "0", "not assessed": "1"}  # fmt: skip
    assert (metrics["Monitor-eligible issuers"], metrics["Treasury values unavailable"]) == ("2", "6 of 18")
    book, by_count = (f for f in monitor_frames(at) if "facilities" in f.columns)
    assert list(by_count["count"]) == ["counted", "admitted, not counted", "all"]
    every = book[book["watch_state"] == "all"].iloc[0]
    assert (int(every["funded"]), int(every["undrawn"]), int(every["facilities"])) == (660, 540, 6)
    watch = monitor_frames(at)[0]
    assert list(watch["name"]) == ["ALPHA CO", "BETA CO", "GAMMA CO", "Hershey"]
    assert any("SIMULATED" in m.value for m in at.markdown)


def beta_first(t, w, x):
    """BETA fires three dimensions, so breadth puts it before ALPHA (two) although its position is later."""
    for r in w["rows"]:
        if r["cik"] == "22":
            r["watch"] = "on"
            r["state"] = "fired" if r["signal"] in ("S1", "S2", "S3") else "cleared"
    for r in x["rows"]:
        if r["cik"] == 22:
            r["watch"] = "on"
    return t, w, x


def test_the_watchlist_keeps_the_views_order(tmp_path, page):
    at = page(*export(tmp_path, beta_first))
    assert list(monitor_frames(at)[0]["name"]) == ["BETA CO", "ALPHA CO", "GAMMA CO", "Hershey"]
    assert at.tabs[2].subheader[0].value == "BETA CO"  # the drill-down starts at the top of the watchlist


def test_the_drilldown_follows_the_selected_issuer(tmp_path, page):
    at = page(*export(tmp_path))
    assert at.tabs[2].subheader[0].value == "ALPHA CO" and not at.info
    at.selectbox[0].select("47111").run()
    assert at.tabs[2].subheader[0].value == "Hershey"
    assert [i.value for i in at.info] == ["No treasury figures in the export for this issuer.",
                                          "No simulated facilities: the reference issuer has no book."]  # fmt: skip
    signals = next(f for f in monitor_frames(at) if "signal" in f.columns and "dimension" in f.columns)
    assert list(signals["signal"]) == [f"S{i}" for i in range(1, 8)]
    at.selectbox[0].select("22").run()
    assert at.tabs[2].subheader[0].value == "BETA CO" and not at.info


@pytest.mark.parametrize("damage", ["a table", "the log"])
def test_a_tampered_export_shows_only_an_error_and_the_case_still_works(tmp_path, page, damage):
    folder, log, pin = export(tmp_path)
    if damage == "a table":
        _append(folder / "fact_exposure.parquet", b"0")
        said = "The export cannot be shown: fact_exposure.parquet differs from the manifest"
    else:
        _append(log, b'{"event": "evidence", "entry_id": null}\n')
        said = f"The export cannot be shown: the export's run-log entry {pin.entry_id[:12]} cannot be read: "
    at = page(folder, log, pin)
    assert not at.exception
    for tab in at.tabs[1:]:
        assert len(tab.error) == 1 and tab.error[0].value.startswith(said)
        assert not tab.dataframe and not tab.metric and not tab.warning and not tab.selectbox
    first = at.tabs[0]
    assert not first.error and len(first.metric) == 7 and len(first.dataframe) == 6
    at.button_group[0].set_value("Downside").run()
    assert "Downside" in at.tabs[0].dataframe[0].value.columns


def test_book_totals_off_the_logged_measures_empty_the_monitors_tabs(tmp_path, page):
    folder, log, _ = export(tmp_path)
    remanifest(folder, lambda m: m["measures"].update({"Simulated undrawn commitment (USD)": "1"}))
    at = page(folder, log, relog(folder, log))
    assert not at.exception and "differ from the export's measures" in at.error[0].value
    assert len(at.error) == 4 and not monitor_frames(at) and not any(tab.warning for tab in at.tabs[1:])


def test_the_core_never_needs_streamlit():
    for path in Path("src/aegis").rglob("*.py"):
        if path.as_posix() != PAGE:
            assert not re.search("streamlit|altair", path.read_text()), path  # altair comes with streamlit
    project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
    assert not any("streamlit" in d for d in project["dependencies"])
    assert project["optional-dependencies"]["app"] == ["streamlit==1.68.0"]
    assert "streamlit==1.68.0" in Path("requirements-lock.txt").read_text().split("\n")


def test_the_page_stays_on_this_mac():
    config = tomllib.loads(Path(".streamlit/config.toml").read_text())
    assert config["browser"]["gatherUsageStats"] is False
    assert config["server"] == {"headless": True, "address": "localhost"}
    assert config["client"]["toolbarMode"] == "minimal"  # no Deploy button


def test_the_chart_colours_are_the_checked_pair_of_each_background():
    """Blue, then orange: OKLab distance 26.6 (light) and 27.5 (dark) as people without red cones see them, 8 needed."""
    theme = tomllib.loads(Path(".streamlit/config.toml").read_text())["theme"]
    assert theme == {"light": {"chartCategoricalColors": ["#257de0", "#f47230"]},
                     "dark": {"chartCategoricalColors": ["#338ced", "#e76624"]}}  # fmt: skip


def test_the_real_page(page):
    at = page()
    assert not at.exception and not at.error
    metrics = {m.label: m.value for m in at.metric}
    assert [metrics[s] for s in ("on", "indeterminate", "off", "not assessed")] == ["2", "20", "1", "23"]
    assert (metrics["Monitor-eligible issuers"], metrics["Treasury values unavailable"]) == ("23", "1654 of 4096")
    assert all([w.value for w in tab.warning] == ["\n\n".join(views.banner(views.load()))] for tab in at.tabs[1:])
