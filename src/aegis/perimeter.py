"""Perimeter changes: cited acquisitions and divestitures, the comparisons they touch, and growth
excluding the disclosed net M&A effect (D-028).

Two curated tables, typed from the filings with verbatim quotes:

- `data/curated/perimeter_events.csv`: one row per event and citing filing (Note 2 of each 10-K, and a
  10-Q only where it changes what the latest 10-K says), so each basis reads its own vintage.
- `data/curated/acquisition_contributions.csv`: the MD&A net-sales bridge's "benefit from net
  acquisitions and divestitures", in percentage points as printed, with the printed total growth.

`flags` marks both fiscal-year comparisons an event touches: the closing year against the year before
(part-year effect) and the year after against the closing year (annualisation). The size tier is a
screening convention (consideration against total assets at the prior year-end), not a measure of
the sales effect. `growth_bridge` subtracts the disclosed contribution from reported growth. The
result is labelled growth excluding the disclosed net M&A effect, not organic growth (currency and
other bridge items remain in it), and an undisclosed contribution is never treated as zero.
`acquisition_cash_tieout` compares note consideration with the cash-flow line and reports the
difference without attributing it.
"""

from __future__ import annotations

import csv
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import duckdb
import pandas as pd

from aegis import market_calendar
from aegis.standardize import statements as st

KINDS = ("acquisition", "divestiture")
NATURES = {
    "revenue": "a business with sales of its own",
    "capacity": "manufacturing assets; no acquired sales",
    "non_operating": "out of operation before the comparison years",
}
PRECISIONS = ("day", "month", "quarter")  # closing date as printed; only its fiscal year is used
ALLOCATIONS = ("preliminary", "final", "")
SOURCES = ("note", "mdna", "")  # where the consideration figure is printed
PERIODS = ("FY", "Q1", "Q2", "H1", "Q3", "9M")  # MD&A periods, each against the same period a year earlier
MATERIAL_SHARE = Decimal("0.05")  # screening convention: consideration / prior year-end total assets
GROWTH_TOLERANCE_PP = Decimal("0.05")  # printed growth has one decimal place
EVENT_COLUMNS = ("event_id", "cik", "accession", "kind", "nature", "name", "closed_date", "date_precision", "segment",
                 "consideration", "consideration_source", "allocation", "terms", "citation", "quotes", "author",
                 "approved_by")  # fmt: skip
CONTRIBUTION_COLUMNS = ("cik", "accession", "fiscal_year", "period", "scope", "measure", "printed_growth_pct",
                        "contribution_pct", "approximate", "attributed_to", "citation", "quotes", "author",
                        "approved_by")  # fmt: skip
FLAG_COLUMNS = ("from_year", "to_year", "effect", "event_id", "name", "kind", "nature", "closed_date", "consideration",
                "size_share", "tier", "accession")  # fmt: skip
BRIDGE_COLUMNS = ("from_year", "to_year", "revenue_from", "revenue_to", "reported_growth_pct", "printed_growth_pct",
                  "growth_check", "contribution_pp", "approximate", "growth_ex_disclosed_ma_pct", "status", "tier",
                  "events", "contribution_accession", "detail")  # fmt: skip
TIEOUT_COLUMNS = ("fiscal_year", "events", "note_consideration", "cash_paid", "residual", "status", "detail")
TIERS = ("material", "minor", "unsized")  # strongest first


def _rows(path: str | Path, columns: tuple[str, ...]) -> list[dict]:
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != columns:
            raise ValueError(f"{path}: columns {reader.fieldnames} differ from {list(columns)}")
        return list(reader)


def _cited(r: dict, where: str) -> None:
    if not (r["citation"].strip() and r["quotes"].strip() and r["author"].strip()):
        raise ValueError(f"{where}: citation, quotes and author are required")


def read_events(path: str | Path) -> pd.DataFrame:
    """Read and validate the event table. An event keeps its identity (kind, nature, closing date) in
    every citing filing; the consideration, segment wording and allocation status may change."""
    rows = _rows(path, EVENT_COLUMNS)
    for r in rows:
        where = f"{r['event_id']} ({r['accession']})"
        _cited(r, where)
        for column, allowed in (("kind", KINDS), ("nature", tuple(NATURES)), ("date_precision", PRECISIONS),
                                ("allocation", ALLOCATIONS), ("consideration_source", SOURCES)):  # fmt: skip
            if r[column] not in allowed:
                raise ValueError(f"{where}: {column} {r[column]!r} not in {allowed}")
        if bool(r["consideration"]) != bool(r["consideration_source"]):
            raise ValueError(f"{where}: consideration and consideration_source go together")
        if r["consideration"] and not r["consideration"].isdigit():
            raise ValueError(f"{where}: consideration must be a whole number of dollars")
        if r["kind"] == "divestiture" and r["allocation"]:
            raise ValueError(f"{where}: a divestiture has no purchase price allocation")
    frame = pd.DataFrame(rows, columns=EVENT_COLUMNS)
    if frame.duplicated(["event_id", "accession"]).any():
        raise ValueError("duplicate (event_id, accession) rows")
    identity = frame.groupby("event_id")[["kind", "nature", "closed_date"]].nunique()
    if (identity > 1).any(axis=None):
        raise ValueError(f"events whose kind, nature or closing date differ between filings: {list(identity.index)}")
    frame["cik"] = frame.cik.astype(int)
    frame["closed_date"] = frame.closed_date.map(date.fromisoformat)
    frame["consideration"] = frame.consideration.map(lambda t: Decimal(t) if t else None)
    frame["approved_by"] = frame.approved_by.map(lambda t: t or None)
    return frame


def read_contributions(path: str | Path) -> pd.DataFrame:
    """Read and validate the MD&A contribution table. A blank contribution means the bridge was read
    and names no acquisition effect: not disclosed, which is not the same as zero."""
    rows = _rows(path, CONTRIBUTION_COLUMNS)
    for r in rows:
        where = f"{r['accession']} {r['fiscal_year']} {r['period']}"
        _cited(r, where)
        if r["period"] not in PERIODS or r["measure"] != "net_sales" or not r["scope"]:
            raise ValueError(f"{where}: unknown period, measure or scope")
        if not r["printed_growth_pct"]:
            raise ValueError(f"{where}: printed_growth_pct is required")
        if bool(r["contribution_pct"]) != (r["approximate"] in ("true", "false")) or (
            not r["contribution_pct"] and r["approximate"]
        ):
            raise ValueError(f"{where}: approximate is true or false with a contribution, blank without one")
    frame = pd.DataFrame(rows, columns=CONTRIBUTION_COLUMNS)
    if frame.duplicated(["accession", "fiscal_year", "period", "scope"]).any():
        raise ValueError("duplicate (accession, fiscal_year, period, scope) rows")
    frame["cik"] = frame.cik.astype(int)
    frame["fiscal_year"] = frame.fiscal_year.astype(int)
    frame["printed_growth_pct"] = frame.printed_growth_pct.map(Decimal)
    frame["contribution_pct"] = frame.contribution_pct.map(lambda t: Decimal(t) if t else None)
    frame["approximate"] = frame.approximate.map({"true": True, "false": False, "": None})
    frame["approved_by"] = frame.approved_by.map(lambda t: t or None)
    return frame


def availability(con: duckdb.DuckDBPyConnection, accessions) -> dict[str, datetime]:
    """The first market close at which each filing may be used (acceptance time, else filing date; D-022)."""
    out = {}
    for accession in sorted(set(accessions)):
        accepted, filed = con.execute(
            """SELECT max(a.accepted_at), coalesce(max(g.filed_date), max(a.filing_date))
               FROM (SELECT ? AS accession) k
               LEFT JOIN filing g ON g.accession = k.accession
               LEFT JOIN filing_acceptance a ON a.accession = k.accession""",
            [accession],
        ).fetchone()
        if filed is None:
            raise LookupError(f"filing {accession} is not in the store; load its companyfacts or submissions first")
        out[accession] = market_calendar.available_at(accepted, filed)[0]
    return out


def select(rows: pd.DataFrame, key: list[str], basis: st.Basis, available: dict[str, datetime]) -> pd.DataFrame:
    """One row per key from the citing filing the basis reads: the first one for as_first_reported,
    otherwise the latest one available at the basis cutoff (none for a key not yet disclosed)."""
    rows = rows.assign(available_at=rows.accession.map(available))
    if basis.cutoff is not None:
        rows = rows[rows.available_at <= market_calendar.cutoff_at(basis.cutoff)]
    rows = rows.sort_values(["available_at", "accession"], kind="stable")
    group = rows.groupby(key, sort=True)
    picked = group.head(1) if basis.kind == "as_first_reported" else group.tail(1)
    return picked.sort_values(key).reset_index(drop=True)


def _line(std: pd.DataFrame, line_item: str) -> dict[int, Decimal]:
    """{fiscal_year: value}; values read through pandas from DuckDB arrive as floats and are converted back."""
    rows = std[std.line_item == line_item]
    values = (Decimal(str(v)) if isinstance(v, float) else v for v in rows.value)
    return dict(zip(rows.fiscal_year.astype(int), values, strict=True))


def _years(std: pd.DataFrame, first_year: int | None, last_year: int | None) -> tuple[int, int]:
    """Default range: the standardized years, plus the year after the last one (annualisation into a
    year not yet reported is still a comparison an analyst will make)."""
    return (first_year or int(std.fiscal_year.min()), last_year or int(std.fiscal_year.max()) + 1)


def flags(events: pd.DataFrame, std: pd.DataFrame, first_year: int | None = None, last_year: int | None = None):
    """One row per (comparison, event) for the selected events (one row per event)."""
    first_year, last_year = _years(std, first_year, last_year)
    assets = _line(std, "total_assets")
    out = []
    for e in events.itertuples(index=False):
        closing = st.fiscal_year_label(e.closed_date)
        base = assets.get(closing - 1)
        share = None if e.consideration is None or not base else e.consideration / base
        tier = "unsized" if share is None else ("material" if share >= MATERIAL_SHARE else "minor")
        for start, effect in ((closing - 1, "part_year"), (closing, "annualisation")):
            if first_year <= start and start + 1 <= last_year:
                out.append([start, start + 1, effect, e.event_id, e.name, e.kind, e.nature, e.closed_date,
                            e.consideration, share, tier, e.accession])  # fmt: skip
    frame = pd.DataFrame(out, columns=FLAG_COLUMNS)
    return frame.sort_values(["from_year", "closed_date", "event_id"]).reset_index(drop=True)


def _growth(before: Decimal | None, after: Decimal | None) -> Decimal | None:
    return None if not before or after is None else (after / before - 1) * 100


def growth_bridge(
    flagged: pd.DataFrame,
    contributions: pd.DataFrame,
    std: pd.DataFrame,
    first_year: int | None = None,
    last_year: int | None = None,
) -> pd.DataFrame:
    """Per comparison: reported net-sales growth, the printed growth it must match, the disclosed net
    M&A contribution, and growth excluding it. `contributions` is the selected table (one row per
    fiscal year and period); interim rows are shown for a year whose annual figures are not out yet."""
    first_year, last_year = _years(std, first_year, last_year)
    revenue = _line(std, "revenue")
    contributions = contributions[contributions.scope == "consolidated"]
    annual = contributions[contributions.period == "FY"].set_index("fiscal_year")
    out = []
    for year in range(first_year + 1, last_year + 1):
        touching = flagged[(flagged.to_year == year)]
        revenue_events = touching[touching.nature == "revenue"]
        reported = _growth(revenue.get(year - 1), revenue.get(year))
        row = annual.loc[year] if year in annual.index else None
        printed = None if row is None else row.printed_growth_pct
        contribution = None if row is None else row.contribution_pct
        if reported is None or printed is None:
            check, residual = "missing_input", None
        else:
            residual = reported - printed
            check = "pass" if abs(residual) <= GROWTH_TOLERANCE_PP else "fail"
        adjusted, detail = None, ""
        if reported is None:
            status = "period_not_reported"
            interim = contributions[(contributions.fiscal_year == year) & (contributions.period != "FY")]
            detail = "; ".join(f"{r.period} {year}: growth {r.printed_growth_pct}%, net M&A "
                               f"{'approximately ' if r.approximate else ''}{r.contribution_pct} pp ({r.accession})"
                               for r in interim.itertuples() if r.contribution_pct is not None)  # fmt: skip
        elif contribution is not None and revenue_events.empty:
            status, detail = "review", "a contribution is printed but no cited revenue event touches this comparison"
        elif contribution is not None:
            status, adjusted = "disclosed", reported - contribution
        elif not revenue_events.empty:
            status = "not_disclosed"
            detail = f"revenue events {', '.join(revenue_events.event_id)}; the bridge names no acquisition effect"
        elif not touching.empty:
            status, adjusted = "no_revenue_perimeter_change", reported
            detail = f"only {', '.join(sorted(set(touching.nature)))} events"
        else:
            status, adjusted = "no_event", reported
        if residual is not None and check == "fail":
            detail = f"{detail}; reported growth differs from the printed growth by {residual:.2f} pp".lstrip("; ")
        tier = next((t for t in TIERS if t in set(touching.tier)), "")
        source = (None, None) if row is None else (row.approximate, row.accession)
        names = ", ".join(dict.fromkeys(touching.event_id))
        out.append([year - 1, year, revenue.get(year - 1), revenue.get(year), _round(reported), printed, check,
                    contribution, source[0], _round(adjusted), status, tier, names, source[1], detail])  # fmt: skip
    return pd.DataFrame(out, columns=BRIDGE_COLUMNS)


def _round(value: Decimal | None) -> Decimal | None:
    return None if value is None else value.quantize(Decimal("0.01"))


def acquisition_cash_tieout(
    events: pd.DataFrame, std: pd.DataFrame, first_year: int | None = None, last_year: int | None = None
) -> pd.DataFrame:
    """Per fiscal year: the consideration printed in Note 2 for acquisitions closed that year, against
    the cash-flow line (net of cash acquired). The difference is reported, not explained or judged;
    a year with an acquisition whose Note 2 prints no amount is `missing_input`."""
    first_year, last_year = _years(std, first_year, min(last_year or 9999, int(std.fiscal_year.max())))
    cash_line = _line(std, "acquisitions")
    acquisitions = events[events.kind == "acquisition"]
    years = acquisitions.closed_date.map(st.fiscal_year_label)
    out = []
    for year in range(first_year, last_year + 1):
        closed = acquisitions[years == year]
        unpriced = closed[closed.consideration_source != "note"]
        note = sum(closed[closed.consideration_source == "note"].consideration, Decimal(0))
        cash = None if year not in cash_line else -cash_line[year]
        if cash is None or not unpriced.empty:
            status, residual = "missing_input", None
            detail = "; ".join(f"{e.event_id}: Note 2 prints no amount" for e in unpriced.itertuples())
            detail = detail or "cash-flow line missing"
        else:
            status, residual = "info", note - cash
            detail = "no acquisitions" if closed.empty and not cash else "difference not attributed" if residual else ""
        out.append([year, ", ".join(closed.event_id), note, cash, residual, status, detail])
    return pd.DataFrame(out, columns=TIEOUT_COLUMNS)
