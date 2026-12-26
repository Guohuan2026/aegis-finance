"""The issuer gate of M4's data QA (slice 1c; Codex FFF4, amended).

An issuer-year passes when its own 10-K's three primary statements have every presented total `pass`: no `fail`
and no `missing_input` (D-127, FFF1-FFF3). An issuer is admitted once three distinct fiscal years pass, each from
its own 10-K. A total reported for the same period in two of the issuer's 10-Ks with different amounts is a
conflicting comparative: the issuer is held for review, not admitted, until it is investigated. A zip that cannot
be read is a refused year. The monitor's own inputs (M4 increment 5) are added to the gate when they exist.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd

from aegis.qa import footing
from aegis.xbrl import filing as xbrl_filing
from aegis.xbrl import taxonomy

YEARS_TO_ADMIT = 3


@dataclass
class Year:
    zip: Path
    entry: str = ""
    fiscal_year_end: date | None = None
    status: str = "refused"  # pass, blocked or refused
    blocking: list[str] = field(default_factory=list)
    rows: pd.DataFrame | None = None


@dataclass
class Issuer:
    name: str
    years: list[Year]
    conflicts: list[str]

    @property
    def passing_years(self) -> list[date]:
        return sorted({y.fiscal_year_end for y in self.years if y.status == "pass" and y.fiscal_year_end})

    @property
    def status(self) -> str:
        if len(self.passing_years) < YEARS_TO_ADMIT:
            return "fail"
        return "review" if self.conflicts else "pass"


def _fiscal_year_end(rows: pd.DataFrame) -> date | None:
    """The latest year the income and cash flow statements present (FFF1); None if none is presented."""
    flows = rows[rows.statement.isin(["income_statement", "cash_flow"]) & rows.start.notna()]
    flows = flows[flows.status != "not_presented"]
    return max(flows.end) if len(flows) else None


def judge(path: Path, cache: Path, manifest: Path) -> Year:
    year = Year(path)
    try:
        got = xbrl_filing.load_zip(path, cache, manifest)
    except xbrl_filing.FilingRefused as exc:
        year.blocking = [f"refused: {exc}"]
        return year
    rows = footing.foot(got)
    year.entry, year.rows, year.fiscal_year_end = got.entry, rows, _fiscal_year_end(rows)
    bad = rows[rows.status.isin(["fail", "missing_input"])]
    year.blocking = [f"{r.status} {r.statement} {r.total} {footing._when((r.start, r.end)) if r.end else ''} "
                     f"{r.detail}".replace("  ", " ").strip() for r in bad.itertuples()]  # fmt: skip
    if year.fiscal_year_end is None:
        year.blocking.append("missing_input no fiscal year presented")
    year.status = "blocked" if year.blocking else "pass"
    return year


def conflict_records(years: list[Year], label: Callable[[Year], str] = lambda y: y.entry) -> list[tuple]:
    """Totals reported for the same period and unit in two of the issuer's 10-Ks with different amounts, as
    (total, start, end, unit, {amount: sorted labels of the filings that report it}), in a fixed order."""
    seen: dict[tuple, dict[Decimal, list[str]]] = defaultdict(lambda: defaultdict(list))
    for y in years:
        if y.rows is None:
            continue
        shown = y.rows[(y.rows.status != "not_presented") & y.rows.expected.notna()]
        for r in shown.drop_duplicates(["total", "start", "end", "unit"]).itertuples():
            seen[(r.total, r.start, r.end, r.unit)][r.expected].append(label(y))
    ordered = sorted(seen.items(), key=lambda kv: (str(kv[0][2]), kv[0][0]))
    return [(*key, {v: sorted(e) for v, e in sorted(amounts.items())}) for key, amounts in ordered if len(amounts) > 1]


def conflicts(years: list[Year]) -> list[str]:
    """Totals reported for the same period and unit in two of the issuer's 10-Ks with different amounts."""
    return [f"{total} {footing._when((start, end))} {unit}: "
            + "; ".join(f"{v:,} in {', '.join(e)}" for v, e in amounts.items())
            for total, start, end, unit, amounts in conflict_records(years)]  # fmt: skip


def gate(folder: Path, cache: Path = taxonomy.CACHE, manifest: Path = taxonomy.MANIFEST) -> list[Issuer]:
    """Every issuer (company folder) in a raw snapshot folder of filing zips."""
    issuers = []
    for company in sorted(p for p in folder.iterdir() if p.is_dir()):
        zips = sorted(company.glob("*-xbrl.zip"))
        if not zips:
            continue
        years = [judge(z, cache, manifest) for z in zips]
        issuers.append(Issuer(company.name, years, conflicts(years)))
    return issuers
