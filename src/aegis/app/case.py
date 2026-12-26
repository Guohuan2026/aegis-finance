"""Read-only views of Hershey's approved case, the first tab of the app (M6 increment 4; Codex BAW; D-240).

They read only `data/public/`, which git holds, so the tab works in every copy of the project and needs no key, no
network and no run. `load` starts with the checks that `aegis reproduce` starts with: the index and the manifest are
the ones the code names, every file has its hash, the log lines are as they were logged, and the index names the whole
case. It then builds every view before the page draws one, so a problem raises CaseError and the page shows that
message and no figure of the case.

What a visitor can choose was all computed and approved in advance: six scenarios with their forecasts and nine
liquidity and credit measures, and two grids of 25 valuations each. Every figure is written as the approved reports
write it (`deliver.core.show`). The one thing worked out here is how far a grid's cell is from its base cell, in the
cents shown. The grids' cells are sensitivities of the base case, not scenarios (D-097). No share price is read, shown
or compared with (H3).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from aegis import reproduce, runlog
from aegis.deliver import stress
from aegis.deliver.core import show

LABELS = (
    "Modelled estimates from SEC filings and public interest rates: not a forecast, not investment advice, not a "
    "credit rating.",
    "No share price is shown here, or compared with the modelled value.",
)
UNVALIDATED = (
    "Only the base case passed the model's benchmark check. The downside and the four stresses did not: they show how "
    "the case reacts to a shock, and are not validated forecasts."
)
REVOLVER = (
    "Every scenario, the base case included, assumes that the bank credit line (the revolver) is not renewed when it "
    "expires in October 2030, and that the commercial paper it backs is repaid then. A gap at that date is a "
    "refinancing to plan for, not a forecast of default."
)
BASE_CASE = (
    "The project's author, Guohuan, chose and approved the key drivers; the others follow the company's history."
)
REFERENCE = re.compile(r" \((?:slice \w+, )?D-\d{3}\)")  # a note for this project's readers, not for a visitor
# A bond's id in the log holds its year and its coupon in thousandths of a percent: hsy-note-2028-4550 pays 4.550%.
NOTE = re.compile(r"hsy-note-\d{4}-(\d)(\d{3})\b")
LINES = (  # statement and line in the approved forecast, and its name on the page; all in $ millions
    ("IS", "revenue", "Revenue"),
    ("IS", "gross_profit", "Gross profit"),
    ("IS", "operating_income", "Operating income"),
    ("IS", "net_income", "Net income"),
    ("CF", "cfo", "Cash from operations"),
    ("CF", "capex", "Capital spending"),
    ("VALVE", "liquidity", "Liquidity at year end"),
    ("VALVE", "funding_gap", "Funding gap at year end"),
)
CHARTS = ("Revenue", "Cash from operations", "Liquidity at year end")
RATIOS = (  # a credit ratio in the log, its name on the page, its unit and digits: as the approved memo writes them
    ("debt_to_ebitda", "Debt / EBITDA", "x", 2),
    ("net_debt_to_ebitda", "Net debt / EBITDA", "x", 2),
    ("ebitda_to_net_interest", "EBITDA / net interest", "x", 1),
    ("fcf_to_debt", "Free cash flow / debt", "%", 0),
)
GRIDS = {  # the approved grid, its title, and the name and the unit of its rows and of its columns
    "value grid wacc-growth": ("Discount rate and long-term growth", ("Discount rate (WACC)", "%"),
                               ("Long-term growth", "%")),
    "value grid margin-growth": ("Gross margin and sales growth", ("Gross margin", "pt"), ("Sales growth", "pt")),
}  # fmt: skip


class CaseError(ValueError):
    """The public files are not the approved ones: the page shows this message and nothing of the case."""


@dataclass(frozen=True)
class Case:
    index: dict
    results: dict[str, dict]  # the command -> its approved result
    forecasts: dict[str, dict[tuple[str, str, int], float]]  # the set -> (statement, line, year) -> $ millions


def load(root: Path = Path(".")) -> dict:
    """Everything the tab shows, from public files that were checked first."""
    try:
        if problems := reproduce.public_files(root):
            raise CaseError(problems[0] + (f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""))
        case = read(root)
        value = case.results["value bridge"]
        return {"as_of": value["bridge"]["cutoff"], "valued_at": value["dcf"]["valuation_date"],
                "headline": headline(case), "scenarios": scenarios(case), "grids": [grid(case, n) for n in GRIDS],
                "credit": credit(case), "sources": sources(case)}  # fmt: skip
    except CaseError:
        raise
    except (OSError, LookupError, TypeError, ValueError) as exc:
        raise CaseError(f"the public files cannot be read: {exc}") from exc


def read(root: Path) -> Case:
    """The approved results and forecasts, as the index names them."""
    index, log = json.loads((root / reproduce.INDEX).read_text()), root / reproduce.EXTRACT
    with runlog.held(log):  # the one cut line is none of the case's, so no line is read without its id
        results = {name: runlog.result_of(r["entry"], log)["result"] for name, r in index["results"].items()}
    forecasts = {
        name: {(g, line, int(y)): v for g, line, y, v in reproduce.forecast_values(
            root / reproduce.FORECASTS / f"{name}.csv")}
        for name in index["forecasts"]
    }  # fmt: skip
    return Case(index, results, forecasts)


def headline(case: Case) -> list[dict]:
    """The case in five figures: the valuation, and the leverage of the last reported year."""
    b, d = case.results["value bridge"]["bridge"], case.results["value bridge"]["dcf"]
    year, last = reproduce.YEAR, _years(case)[-1]
    leverage = _ratio(case, "debt_to_ebitda", year)
    return [
        {"label": "Modelled value per share", "value": show(b["per_share"], "$ a share"),
         "note": f"At {d['valuation_date']}, the last balance sheet. Carried forward to {b['cutoff']}: "
                 f"{show(b['per_share_at_cutoff'], '$ a share')}."},
        {"label": "Modelled enterprise value, $m", "value": show(d["enterprise_value"], "$m"),
         "note": f"{show(d['terminal_share'], '%', 0)} of it lies beyond FY{last}."},
        {"label": "Discount rate (WACC)", "value": show(d["wacc"], "%", 2),
         "note": "The yearly return that lenders and shareholders together require."},
        {"label": "Long-term growth", "value": show(d["growth"], "%", 2),
         "note": f"A year, from FY{last + 1} on."},
        {"label": f"Debt / EBITDA, FY{year}", "value": show(leverage["value"], "x", 2),
         "note": f"{leverage['basis'].capitalize()}, from the company's filings."},
    ]  # fmt: skip


def scenarios(case: Case) -> list[dict]:
    """The six scenarios in the order of the approved headroom table: what changes in each, whether its set passed the
    benchmark check, its forecast lines, its measures and its charts."""
    out = []
    for name, column in zip(case.index["forecasts"], _columns(case), strict=True):
        about = case.index["forecasts"][name]["label"].partition(": ")[2]
        about = BASE_CASE if name == reproduce.BASE else REFERENCE.sub("", about[0].upper() + about[1:]) + "."
        out.append({"name": _name(column), "about": about, "validated": column["validation"] == "passed",
                    "run_id": column["run_id"], "measures": measures(case, column), "forecast": forecast(case, name),
                    "charts": {label: series(case, name, _name(column), label) for label in CHARTS}})  # fmt: skip
    return out


def forecast(case: Case, name: str) -> list[dict]:
    """The main lines of one scenario's approved forecast by fiscal year, $ millions."""
    f = case.forecasts[name]
    return [{"$ millions": label, **{f"FY{y}": show(f[g, line, y], "$m") for y in _years(case)}}
            for g, line, label in LINES]  # fmt: skip


def series(case: Case, name: str, shown: str, label: str) -> list[dict]:
    """One line by fiscal year, the base beside the scenario (the base alone when it is the scenario)."""
    ((g, line),) = [(g, line) for g, line, of in LINES if of == label]
    picked = {_name(_columns(case)[0]): reproduce.BASE, shown: name}
    return [{"Year": f"FY{y}", **{n: case.forecasts[s][g, line, y] for n, s in picked.items()}} for y in _years(case)]


def measures(case: Case, column: dict) -> list[dict]:
    """The nine liquidity and credit measures of one scenario beside the base, with the logged change, and when each
    falls."""
    base = _columns(case)[0]
    changes = {c["key"]: c["change"] for c in case.results["liquidity headroom"]["changes"]
               if c["scenario"] == column["scenario"]}  # fmt: skip
    rows = []
    for key, label, unit in stress.MEASURES:
        digits = 2 if unit == "x" else 1
        (was,), (now,) = ([m for m in c["measures"] if m["key"] == key] for c in (base, column))
        row = {"Measure": label, _name(base): show(was["value"], unit, digits, "none")}
        if column is base:
            rows.append(row | {"When": _when(was)})
            continue
        change = show(changes[key], f"{unit} change", digits, "by date" if key == "first_gap" else "n.a.")
        rows.append(row | {_name(column): show(now["value"], unit, digits, "none"), "Change": change,
                           f"When, {_name(base)}": _when(was), f"When, {_name(column)}": _when(now)})  # fmt: skip
    return rows


def grid(case: Case, name: str) -> dict:
    """One approved grid of values per share: the steps of its rows and columns, each cell with how far it is from the
    base cell, and where the base cell is."""
    g, (title, row, col) = case.results[name]["grid"], GRIDS[name]
    i, j = len(g["rows"]) // 2, len(g["cols"]) // 2  # both grids move each way from the base in the middle
    if g["cells"][i][j]["value"] != case.results["value bridge"]["bridge"]["per_share"]:
        raise CaseError(f"{name}: its middle cell is not the approved value per share")
    shown = [[show(c["value"], "$ a share") for c in line] for line in g["cells"]]
    base = _cents(shown[i][j])
    return {"title": title, "row": row[0], "col": col[0], "base": (i, j),
            "rows": [_step(x, row[1]) for x in g["rows"]], "cols": [_step(x, col[1]) for x in g["cols"]],
            "cells": [[{"value": v, "change": f"{_cents(v) - base:+,.2f} from the base case" if (r, c) != (i, j) else
                        "the base case"} for c, v in enumerate(line)] for r, line in enumerate(shown)]}  # fmt: skip


def credit(case: Case) -> list[dict]:
    """Four credit ratios by fiscal year: reported history, then the base case as modelled."""
    years = sorted({m["fiscal_year"] for m in case.results["credit metrics"]["metrics"]})
    return [{"Year": f"FY{y}", "Basis": _ratio(case, RATIOS[0][0], y)["basis"].partition(",")[0],
             **{label: show(_ratio(case, key, y)["value"], unit, n) for key, label, unit, n in RATIOS}}
            for y in years]  # fmt: skip


def sources(case: Case) -> list[dict]:
    """The approved run-log entry behind each result, and the approved run behind each forecast."""
    return [{"Figure": name, "Run-log entry or run": r["entry"][:12]} for name, r in case.index["results"].items()] + [
        {"Figure": f"forecast {name}", "Run-log entry or run": f["approved_run"]}
        for name, f in case.index["forecasts"].items()
    ]


def _columns(case: Case) -> list[dict]:
    return case.results["liquidity headroom"]["columns"]


def _name(column: dict) -> str:
    name = stress.NAMES[column["scenario"]]
    return f"{name} stress" if column["scenario"].startswith("stress_") else name


def _when(measure: dict) -> str:
    """Where a measure falls, with a bond's id spelled out; that commercial paper is repaid is said in REVOLVER."""
    return NOTE.sub(r"the \1.\2% note", measure["at"] or "none").replace("; CP repaid)", ")")


def _years(case: Case) -> list[int]:
    """The five forecast years: the balance sheet's lines also have the opening one."""
    return sorted(y for g, line, y in case.forecasts[reproduce.BASE] if (g, line) == LINES[0][:2])


def _ratio(case: Case, key: str, year: int) -> dict:
    (one,) = [m for m in case.results["credit metrics"]["metrics"] if (m["metric_id"], m["fiscal_year"]) == (key, year)]
    return one


def _cents(shown: str) -> Decimal:
    return Decimal(shown.removeprefix("$").replace(",", ""))


def _step(x: float, unit: str) -> str:
    return "as in the base case" if unit == "pt" and x == 0 else show(x, unit, 0 if unit == "pt" else 2)
