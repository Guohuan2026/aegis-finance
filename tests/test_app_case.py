"""M6 increment 4: the views of Hershey's approved case (D-240, Codex BAW). Each figure is held to the approved stress
report, the published forecasts or the approved log lines, read here without the views; and a public file that is not
the approved one leaves nothing to show."""

from __future__ import annotations

import csv
import json
import re
import shutil
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest

from aegis import release, reproduce
from aegis.app import case

ROOT = Path(__file__).resolve().parents[1]
STRESS = ROOT / "docs/deliverables/hsy/2026-11-28/stress_report/stress_report.md"
FORECAST = {  # the page's name of a line, and the line in the published file
    "Revenue": "IS,revenue", "Gross profit": "IS,gross_profit", "Operating income": "IS,operating_income",
    "Net income": "IS,net_income", "Cash from operations": "CF,cfo", "Capital spending": "CF,capex",
    "Liquidity at year end": "VALVE,liquidity", "Funding gap at year end": "VALVE,funding_gap"}  # fmt: skip
SETS = {"Base": "hsy_base", "Downside": "hsy_downside", "Revenue stress": "hsy_stress_revenue",
        "Margin stress": "hsy_stress_margin", "Rates stress": "hsy_stress_rates",
        "Inventory stress": "hsy_stress_inventory"}  # fmt: skip
YEARS = [f"FY{y}" for y in range(2026, 2031)]


@pytest.fixture(scope="module")
def shown():
    return case.load(ROOT)


@pytest.fixture(scope="module")
def logged():
    """The approved results as the published lines hold them."""
    index = json.loads((ROOT / reproduce.INDEX).read_text())
    lines = [json.loads(line) for line in (ROOT / reproduce.EXTRACT).read_text().splitlines()]
    results = {e["entry_id"]: e["result"] for e in lines if "result" in e}
    return {name: results[r["entry"]] for name, r in index["results"].items()}


@pytest.fixture
def copy(tmp_path):
    shutil.copytree(ROOT / reproduce.PUBLIC, tmp_path / reproduce.PUBLIC)
    return tmp_path


def one(rows: list[dict], **where) -> dict:
    (row,) = [r for r in rows if all(r[k] == v for k, v in where.items())]
    return row


def test_the_headline_is_the_approved_valuation(shown, logged):
    assert {h["label"]: h["value"] for h in shown["headline"]} == {
        "Modelled value per share": "$174.58", "Modelled enterprise value, $m": "43,002.3",
        "Discount rate (WACC)": "6.58%", "Long-term growth": "2.50%", "Debt / EBITDA, FY2025": "2.78x"}  # fmt: skip
    assert [h["note"] for h in shown["headline"]] == [
        "At 2026-09-27, the last balance sheet. Carried forward to 2026-11-28: $176.75.",
        "83% of it lies beyond FY2030.",
        "The yearly return that lenders and shareholders together require.",
        "A year, from FY2031 on.", "Reported history, from the company's filings."]  # fmt: skip
    assert (shown["as_of"], shown["valued_at"]) == ("2026-11-28", "2026-09-27")
    # the valuation covers the rest of FY2026 and four whole years, and then the terminal value (Codex BAX1)
    assert [f["label"] for f in logged["value bridge"]["dcf"]["flows"]] == [
        "stub 2026-09-27 to 2026-12-31", "FY2027", "FY2028", "FY2029", "FY2030"]  # fmt: skip


def test_the_scenarios_say_what_changes_and_that_only_the_base_is_validated(shown, logged):
    assert {s["name"]: s["about"] for s in shown["scenarios"]} == {
        "Base": "The project's author, Guohuan, chose and approved the key drivers; the others follow the company's "
                "history.",
        "Downside": "A cocoa squeeze, volume loss and dearer funding from FY2027.",
        "Revenue stress": "Sales growth 2 points lower, FY2027-FY2030.",
        "Margin stress": "Gross margin 4 points lower, FY2027-FY2030.",
        "Rates stress": "New borrowing 2 points dearer, FY2027-FY2030.",
        "Inventory stress": "Inventory held 10 days longer, FY2027-FY2030."}  # fmt: skip
    assert [s["name"] for s in shown["scenarios"] if s["validated"]] == ["Base"]
    index = json.loads((ROOT / reproduce.INDEX).read_text())["forecasts"]
    columns = logged["liquidity headroom"]["columns"]
    for s, column in zip(shown["scenarios"], columns, strict=True):
        assert s["run_id"] == index[SETS[s["name"]]]["approved_run"] == column["run_id"]


def tables(text: str) -> list[list[list[str]]]:
    """The tables of a report: rows of cells."""
    blocks = re.findall(r"(?:^\|.*\n)+", text, re.M)
    return [[[c.strip() for c in line.strip("|").split("|")] for line in b.splitlines()] for b in blocks]


def test_the_measures_are_those_of_the_approved_stress_report(shown):
    found = tables(STRESS.read_text())
    (values,) = [t for t in found if t[0][:2] == ["Measure", "Base"]]
    (changes,) = [t for t in found if t[0][:2] == ["Measure", "Downside"]]
    (where,) = [t for t in found if t[0][:2] == ["Scenario", "First funding gap"]]
    names = [s["name"].removesuffix(" stress") for s in shown["scenarios"]]
    assert values[0][1:] == names and changes[0][1:] == names[1:] and [r[0] for r in where[2:]] == names
    for n, s in enumerate(shown["scenarios"]):
        assert [r["Measure"] for r in s["measures"]] == [r[0] for r in values[2:]] == [r[0] for r in changes[2:]]
        assert [r["Base"] for r in s["measures"]] == [r[1] for r in values[2:]]
        if n:
            assert [r[s["name"]] for r in s["measures"]] == [r[n + 1] for r in values[2:]]
            assert [r["Change"] for r in s["measures"]] == [r[n] for r in changes[2:]]
        when = "When" if n == 0 else f"When, {s['name']}"
        for at, label in enumerate(("First funding gap, $m", "Largest funding gap, $m", "Peak revolver draw, $m",
                                    "Tightest covenant window"), 1):  # fmt: skip
            said = where[2 + n][at].replace("; CP repaid", "").replace(
                "hsy-note-2028-4550", "the 4.550% note").replace("hsy-note-2030-1700", "the 1.700% note")  # fmt: skip
            assert one(s["measures"], Measure=label)[when] == said
            if n:
                base = one(shown["scenarios"][0]["measures"], Measure=label)["When"]
                assert one(s["measures"], Measure=label)["When, Base"] == base


def test_a_note_s_id_is_spelled_out_as_its_own_terms():
    with (ROOT / "data/curated/debt_instruments.csv").open(newline="") as fh:
        notes = {r["instrument_id"]: r for r in csv.DictReader(fh) if r["kind"] == "note"}
    assert len(notes) > 5
    for name, r in notes.items():
        said = case._when({"at": f"{r['maturity_date']} ({name} matures)"})
        assert said == f"{r['maturity_date']} (the {r['coupon_pct']}% note matures)"
    assert case._when({"at": None}) == "none"


def test_the_forecast_lines_and_the_charts_are_the_published_forecasts(shown):
    raw = {}
    for name, stem in SETS.items():
        with (ROOT / reproduce.FORECASTS / f"{stem}.csv").open(newline="") as fh:
            raw[name] = {(f"{r['group']},{r['line']}", f"FY{r['fiscal_year']}"): float(r["value"])
                         for r in csv.DictReader(fh)}  # fmt: skip
    for s in shown["scenarios"]:
        rows = {r["$ millions"]: r for r in s["forecast"]}
        assert list(rows) == list(FORECAST) and all(list(r) == ["$ millions", *YEARS] for r in s["forecast"])
        for label, line in FORECAST.items():
            for year in YEARS:
                assert rows[label][year] == f"{raw[s['name']][line, year]:,.1f}"
        assert list(s["charts"]) == ["Revenue", "Cash from operations", "Liquidity at year end"]
        for label, drawn in s["charts"].items():
            both = ["Base"] if s["name"] == "Base" else ["Base", s["name"]]  # the base first, so it keeps its colour
            assert [list(r) for r in drawn] == [["Year", *both]] * 5 and [r["Year"] for r in drawn] == YEARS
            for r in drawn:
                assert all(r[n] == pytest.approx(raw[n][FORECAST[label], r["Year"]], rel=1e-9) for n in both)
    # a scenario is not the base again: each differs from it in a line that the page shows
    assert all(s["forecast"] != shown["scenarios"][0]["forecast"] for s in shown["scenarios"][1:])


STEPS = {"value grid wacc-growth": (["5.58%", "6.08%", "6.58%", "7.08%", "7.58%"],
                                    ["1.50%", "2.00%", "2.50%", "3.00%", "3.50%"]),
         "value grid margin-growth": (["-2 pt", "-1 pt", "as in the base case", "+1 pt", "+2 pt"],) * 2}  # fmt: skip


def test_each_grid_cell_is_the_logged_one_and_its_change_adds_up(shown, logged):
    assert [(g["title"], g["row"], g["col"]) for g in shown["grids"]] == [
        ("Discount rate and long-term growth", "Discount rate (WACC)", "Long-term growth"),
        ("Gross margin and sales growth", "Gross margin", "Sales growth")]  # fmt: skip
    assert [logged[name]["grid"][k] for name in STEPS for k in ("row_label", "col_label")] == [
        "WACC", "g", "gross margin", "revenue growth"]  # fmt: skip
    for g, (name, steps) in zip(shown["grids"], STEPS.items(), strict=True):
        raw = logged[name]["grid"]
        assert (g["rows"], g["cols"]) == steps and g["base"] == (2, 2)
        assert [len(line) for line in g["cells"]] == [5] * 5
        for i, line in enumerate(g["cells"]):
            for j, cell in enumerate(line):
                assert cell["value"] == f"${raw['cells'][i][j]['value']:,.2f}"
                if (i, j) == (2, 2):
                    assert cell == {"value": "$174.58", "change": "the base case"}
                    continue
                change, words = cell["change"].split(" ", 1)
                assert words == "from the base case" and change[0] in "+-"
                assert Decimal(cell["value"][1:]) - Decimal("174.58") == Decimal(change)
    dear, cheap = (shown["grids"][0]["cells"][i][2]["change"] for i in (4, 0))
    assert dear.startswith("-") and cheap.startswith("+")  # a higher discount rate is worth less, not more


def test_the_credit_ratios_are_the_logged_ones(shown, logged):
    raw = {(m["metric_id"], m["fiscal_year"]): m for m in logged["credit metrics"]["metrics"]}
    assert [r["Year"] for r in shown["credit"]] == [f"FY{y}" for y in range(2019, 2031)]
    for r in shown["credit"]:
        year = int(r["Year"][2:])
        assert r["Basis"] == ("reported history" if year <= 2025 else "modelled")
        assert raw["debt_to_ebitda", year]["basis"].startswith(r["Basis"])
        assert r["Debt / EBITDA"] == f"{raw['debt_to_ebitda', year]['value']:.2f}x"
        assert r["Net debt / EBITDA"] == f"{raw['net_debt_to_ebitda', year]['value']:.2f}x"
        assert r["EBITDA / net interest"] == f"{raw['ebitda_to_net_interest', year]['value']:.1f}x"
        assert r["Free cash flow / debt"] == f"{raw['fcf_to_debt', year]['value'] * 100:.0f}%"


def test_the_sources_name_every_entry_and_every_run(shown):
    index = json.loads((ROOT / reproduce.INDEX).read_text())
    said = {r["Figure"]: r["Run-log entry or run"] for r in shown["sources"]}
    assert said == {n: r["entry"][:12] for n, r in index["results"].items()} | {
        f"forecast {n}": f["approved_run"] for n, f in index["forecasts"].items()}  # fmt: skip
    assert len(said) == 15 + 6


def words(x: object):
    if isinstance(x, dict | list | tuple):
        for v in (*x.keys(), *x.values()) if isinstance(x, dict) else x:
            yield from words(v)
    else:
        yield str(x)


def test_nothing_shown_is_a_share_price_or_measured_against_one(shown):
    text = "\n".join([*words(shown), *case.LABELS, case.UNVALIDATED, case.REVOLVER])
    assert len(text) > 5_000 and "No share price is shown here" in text
    assert not re.search(r"(?i)\bclos(?:e|ing)\b|market|upside|premium|discount to|valued\b|per cent of", text)
    assert release._found(text, release.typed_closes(ROOT / release.PRICES)) == []  # the closes are on this Mac only


# ---- a file that is not the approved one


DAMAGE = {
    "a forecast": (lambda d: (d / "forecasts/hsy_downside.csv").write_text("group,line,fiscal_year,value\n"),
                   "data/public/forecasts/hsy_downside.csv: not the approved run's file"),
    "a forecast less": (lambda d: (d / "forecasts/hsy_stress_rates.csv").unlink(),
                        "data/public/forecasts/hsy_stress_rates.csv: missing"),
    "a file more": (lambda d: (d / "forecasts/hsy_upside.csv").write_text("x"),
                    "data/public/forecasts/hsy_upside.csv: not in the index"),
    "the results": (lambda d: (d / "run_log_extract.jsonl").write_text(
        (d / "run_log_extract.jsonl").read_text().replace("174.5", "184.5")),
        "data/public/run_log_extract.jsonl: not the file CHECKSUMS.json describes"),
    "the index": (lambda d: (d / "CHECKSUMS.json").write_text((d / "CHECKSUMS.json").read_text() + " "),
                  "data/public/CHECKSUMS.json: not the file this version of the code names"),
    "no index": (lambda d: (d / "CHECKSUMS.json").unlink(), "the public files cannot be read: "),
    "no folder": (shutil.rmtree, "the public files cannot be read: "),
}  # fmt: skip


@pytest.mark.parametrize("what", DAMAGE)
def test_a_public_file_that_is_not_the_approved_one_leaves_nothing_to_show(copy, what):
    damage, said = DAMAGE[what]
    damage(copy / reproduce.PUBLIC)
    with pytest.raises(case.CaseError) as refused:
        case.load(copy)
    assert str(refused.value).startswith(said)


def test_more_than_one_problem_is_counted(copy):
    for name in ("hsy_base", "hsy_downside"):
        (copy / reproduce.FORECASTS / f"{name}.csv").write_text("changed")
    with pytest.raises(case.CaseError, match=r"hsy_base\.csv: not the approved run's file \(and 1 more\)$"):
        case.load(copy)


def test_a_view_that_cannot_be_built_is_an_error_too(monkeypatch):
    monkeypatch.setattr(case, "RATIOS", (*case.RATIOS, ("no_such_ratio", "No such ratio", "x", 2)))
    with pytest.raises(case.CaseError, match="the public files cannot be read: "):
        case.load(ROOT)


def test_a_change_is_the_difference_of_the_cents_shown():
    c = case.read(ROOT)
    results = deepcopy(c.results)
    cells = results["value grid wacc-growth"]["grid"]["cells"]
    base = cells[2][2]["value"] = results["value bridge"]["bridge"]["per_share"] = 174.584
    cells[2][3]["value"] = base + 0.012  # 174.596: 0.012 more, and yet $174.60 stands beside $174.58
    line = case.grid(case.Case(c.index, results, c.forecasts), "value grid wacc-growth")["cells"][2]
    assert (line[2]["value"], line[3]) == ("$174.58", {"value": "$174.60", "change": "+0.02 from the base case"})


def test_a_grid_must_stand_around_the_approved_value():
    c = case.read(ROOT)
    changed = deepcopy(c.results)
    changed["value grid wacc-growth"]["grid"]["cells"][2][2]["value"] += 0.001
    with pytest.raises(case.CaseError, match="value grid wacc-growth: its middle cell is not the approved value"):
        case.grid(case.Case(c.index, changed, c.forecasts), "value grid wacc-growth")
