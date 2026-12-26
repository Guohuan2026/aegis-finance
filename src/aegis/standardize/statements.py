"""Standardized annual statements on a coherent filing basis.

Each statement-period (for example the FY2023 income statement) comes from exactly one filing, so
figures from different vintages are never mixed. Line items are resolved per filing from an ordered
list of candidate concepts, because filers switch tags between years.

Sign convention: income-statement lines carry their effect on income (expenses negative); cash-flow
lines carry their effect on cash (outflows negative); balance-sheet lines are positive balances.
"""

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import duckdb
import pandas as pd

from aegis import market_calendar

HERE = Path(__file__).parent
ANNUAL_DAYS = (350, 380)  # 52/53-week years included
MIN_FACTS_PER_PERIOD = 5  # ignore stray annual periods with a handful of facts
ANCHORS = {"IS": "revenue", "BS": "total_assets", "CF": "cfo"}  # a filing "has" a statement if it has this line
STATEMENTS = ("IS", "BS", "CF")
STD_COLUMNS = (
    "cik", "basis", "fiscal_year", "period_start", "period_end", "statement", "line_item", "value",
    "source", "concept", "accession", "override_id", "fact_id",
)  # fmt: skip


@dataclass(frozen=True)
class LineItem:
    name: str
    statement: str
    period: str  # duration | instant (at period end) | opening (at the day before period start)
    required: bool
    formula: tuple[tuple[int, str], ...]  # derived lines only: signed terms
    label: str


@dataclass(frozen=True)
class Basis:
    """'as_first_reported': each fiscal year from the original 10-K for that year.
    'as_of': the latest annual filing available at the market close of `cutoff` (no cutoff: latest
    available). Availability uses EDGAR's acceptance time; see `market_calendar.available_at`."""

    kind: str
    cutoff: date | None = None

    @classmethod
    def parse(cls, text: str) -> Basis:
        if text == "as_first_reported":
            return cls("as_first_reported")
        if text == "latest":
            return cls("as_of")
        if text.startswith("as_of:"):
            return cls("as_of", date.fromisoformat(text.removeprefix("as_of:")))
        raise ValueError(f"unknown basis {text!r} (as_first_reported | latest | as_of:YYYY-MM-DD)")

    @property
    def label(self) -> str:
        if self.kind == "as_first_reported":
            return "as_first_reported"
        return f"as_of:{self.cutoff.isoformat()}" if self.cutoff else "latest"


@dataclass(frozen=True)
class FilingPeriod:
    accession: str
    form: str
    filed: date
    fiscal_year: int
    start: date
    end: date
    current: bool  # the filing's own fiscal year, not a comparative column
    accepted_at: datetime | None = None  # EDGAR acceptance time (UTC), when the submissions feed is loaded

    @property
    def available_at(self) -> datetime:
        """The first market close at which this filing may be used (UTC)."""
        return market_calendar.available_at(self.accepted_at, self.filed)[0]


def load_line_items(path: Path = HERE / "line_items.csv") -> dict[str, LineItem]:
    items = {}
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            terms = tuple((1 if t[0] == "+" else -1, t[1:]) for t in r["formula"].split())
            items[r["line_item"]] = LineItem(
                r["line_item"], r["statement"], r["period"], r["required"] == "1", terms, r["label"]
            )
    return items


def load_concept_map(path: Path = HERE / "concept_map.csv") -> dict[str, list[tuple[str, int]]]:
    with open(path, newline="") as fh:
        rows = sorted(csv.DictReader(fh), key=lambda r: (r["line_item"], int(r["priority"])))
    out: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for r in rows:
        out[r["line_item"]].append((r["concept"], int(r["sign"])))
    return dict(out)


def fiscal_year_label(end: date) -> int:
    """The calendar year in which the fiscal year ends; a 52/53-week year ending in the first week
    of January belongs to the previous year."""
    return end.year - 1 if end.month == 1 and end.day <= 7 else end.year


def annual_periods(con: duckdb.DuckDBPyConnection, cik: int) -> list[FilingPeriod]:
    """Every annual (fiscal-year) period reported in each 10-K or 10-K/A, current and comparative."""
    rows = con.execute(
        """SELECT g.accession, g.form, g.filed_date, a.accepted_at, f.period_start, f.period_end, count(*)
           FROM fact f JOIN filing g ON g.accession = f.accession
           LEFT JOIN filing_acceptance a ON a.accession = g.accession
           WHERE f.cik = ? AND g.form IN ('10-K', '10-K/A') AND f.taxonomy = 'us-gaap'
             AND f.period_start IS NOT NULL
             AND date_diff('day', f.period_start, f.period_end) BETWEEN ? AND ?
           GROUP BY ALL""",
        [cik, *ANNUAL_DAYS],
    ).fetchall()
    starts: dict[str, dict[date, Counter]] = defaultdict(lambda: defaultdict(Counter))
    meta = {}
    for accn, form, filed, accepted, start, end, n in rows:
        meta[accn] = (form, filed, accepted)
        starts[accn][end][start] += n
    out = []
    for accn, by_end in starts.items():
        form, filed, accepted = meta[accn]
        ends = sorted((e for e, c in by_end.items() if c.total() >= MIN_FACTS_PER_PERIOD), reverse=True)
        for rank, end in enumerate(ends):
            start = by_end[end].most_common(1)[0][0]
            out.append(FilingPeriod(accn, form, filed, fiscal_year_label(end), start, end, rank == 0, accepted))
    return out


def _fact_index(con: duckdb.DuckDBPyConnection, cik: int) -> dict[tuple, tuple[Decimal, str]]:
    rows = con.execute(
        """SELECT accession, concept, period_start, period_end, value, fact_id FROM fact
           WHERE cik = ? AND taxonomy = 'us-gaap' AND unit = 'USD'""",
        [cik],
    ).fetchall()
    return {(a, c, s, e): (v, fid) for a, c, s, e, v, fid in rows}


def _overrides(con: duckdb.DuckDBPyConnection, cik: int) -> dict[tuple, tuple[str, str, Decimal]]:
    rows = con.execute(
        "SELECT accession, fiscal_year, line_item, override_id, kind, value FROM override WHERE cik = ?", [cik]
    ).fetchall()
    return {(a, fy, li): (oid, kind, v) for a, fy, li, oid, kind, v in rows}


def _period_key(item: LineItem, p: FilingPeriod) -> tuple[date | None, date]:
    if item.period == "duration":
        return (p.start, p.end)
    if item.period == "instant":
        return (None, p.end)
    return (None, p.start - timedelta(days=1))


def _lookup(item: LineItem, cmap: dict, facts: dict, p: FilingPeriod) -> tuple[str, Decimal, str] | None:
    """(concept, signed value, fact_id) of the first candidate concept the filing reports."""
    start, end = _period_key(item, p)
    for concept, sign in cmap.get(item.name, ()):
        hit = facts.get((p.accession, concept, start, end))
        if hit is not None:
            return concept, hit[0] * sign, hit[1]
    return None


def _source(
    basis: Basis, candidates: list[FilingPeriod], statement: str, items: dict, cmap: dict, facts: dict
) -> FilingPeriod | None:
    """The single filing a statement-period is taken from under the basis."""
    if basis.kind == "as_first_reported":
        originals = sorted((p for p in candidates if p.current and p.form == "10-K"), key=lambda p: p.filed)
        return originals[0] if originals else None
    anchor = items[ANCHORS[statement]]
    for p in sorted(candidates, key=lambda p: (p.filed, p.accession), reverse=True):
        if _lookup(anchor, cmap, facts, p) is not None:
            return p
    return None


def standardize(
    con: duckdb.DuckDBPyConnection,
    cik: int,
    basis: Basis,
    *,
    items: dict[str, LineItem] | None = None,
    cmap: dict[str, list[tuple[str, int]]] | None = None,
) -> pd.DataFrame:
    items = items or load_line_items()
    cmap = cmap or load_concept_map()
    cutoff = None if basis.cutoff is None else market_calendar.cutoff_at(basis.cutoff)
    periods = [p for p in annual_periods(con, cik) if cutoff is None or p.available_at <= cutoff]
    facts = _fact_index(con, cik)
    overrides = _overrides(con, cik)
    by_year: dict[int, list[FilingPeriod]] = defaultdict(list)
    for p in periods:
        by_year[p.fiscal_year].append(p)
    rows = []
    for fiscal_year in sorted(by_year):
        for statement in STATEMENTS:
            p = _source(basis, by_year[fiscal_year], statement, items, cmap, facts)
            if p is None:
                continue
            values: dict[str, Decimal] = {}
            stmt_items = [i for i in items.values() if i.statement == statement]
            for item in (i for i in stmt_items if not i.formula):
                found = _lookup(item, cmap, facts, p)
                override = overrides.get((p.accession, fiscal_year, item.name))
                concept, value, fact_id = found if found else (None, None, None)
                source, override_id = ("fact" if found else None), None
                if override:
                    override_id, kind, override_value = override
                    if (kind == "supplement") == bool(found):
                        reason = "the filing reports it" if found else "the filing has no value to correct"
                        raise ValueError(f"{kind} {override_id} cannot apply to {item.name}: {reason}")
                    value, source = override_value, "override"
                if value is None:
                    continue
                values[item.name] = value
                start, end = _period_key(item, p)
                rows.append([cik, basis.label, fiscal_year, start, end, statement, item.name, value, source,
                             concept, p.accession, override_id, fact_id])  # fmt: skip
            for item in (i for i in stmt_items if i.formula):
                if all(name in values for _, name in item.formula):
                    value = sum((sign * values[name] for sign, name in item.formula), Decimal(0))
                    start, end = _period_key(item, p)
                    rows.append([cik, basis.label, fiscal_year, start, end, statement, item.name, value, "derived",
                                 None, p.accession, None, None])  # fmt: skip
    return pd.DataFrame(rows, columns=STD_COLUMNS)
