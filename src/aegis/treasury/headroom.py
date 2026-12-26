"""The headroom table: the verified base run beside named kept runs (M3 increment 4, slice 4b-ii; CC10, D-083).

Each column is one run through the tools already built, with their methods unchanged: the quarterly liquidity
schedule (§18.2), the rolling covenant (§18.4), corporate CFADS (§16) and the credit metrics (§15). Each row is one
measure with where or when it falls, and each named run also shows its change from the base. A run that failed
validation keeps its label: review evidence, not validated (D-061, D-082).

- **Minimum liquidity, annual**: the run's lowest year-end liquidity (cash plus undrawn committed capacity, the
  D-006 measure).
- **Minimum liquidity, quarterly**: the same measure at the lowest dated checkpoint of the quarterly schedule.
- **First funding gap**, **peak revolver draw**, **refinancing need** (summed): as `aegis liquidity quarterly`. The
  first gap's amount has no change column: an earlier, smaller first gap is worse, so its date is compared instead.
- **Largest funding gap**: the deepest cash shortfall below zero at any checkpoint.
- **Tightest covenant window**: the lowest modelled Section 5.03 ratio and its window end.
- **Lowest DSCR** (gross, before refinancing) and **highest total debt / EBITDA** over the forecast years.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb

from aegis.credit import cfads, covenants, maturities, metrics
from aegis.treasury import coverage, liquidity, seasonality

LEVERAGE = "debt_to_ebitda"
RATIOS = ("tightest_covenant", "lowest_dscr", "highest_leverage")  # x; the other rows are $m
NO_CHANGE = ("first_gap",)  # compared by date (D-083)


@dataclass(frozen=True)
class Measure:
    key: str
    label: str
    value: float | None  # $m, or a ratio for the last three; None when there is none (no gap, no need)
    at: str  # the date, year or window it falls in; "" when there is none


@dataclass(frozen=True)
class Column:
    run_id: str
    scenario: str
    validation: str
    basis: str
    measures: tuple[Measure, ...]
    passed: bool  # the schedule's checks and its year-end bridges (as `aegis liquidity quarterly`)

    def get(self, key: str) -> Measure:
        (m,) = [m for m in self.measures if m.key == key]
        return m


ROWS = (
    ("min_liquidity_annual", "minimum liquidity, annual year ends ($m)"),
    ("min_liquidity_quarterly", "minimum liquidity, quarterly checkpoints ($m)"),
    ("first_gap", "first funding gap ($m)"),
    ("largest_gap", "largest funding gap ($m)"),
    ("peak_draw", "peak revolver draw ($m)"),
    ("refinancing_need", "refinancing need, total ($m)"),
    ("tightest_covenant", "tightest covenant window (PTI / CIE, x)"),
    ("lowest_dscr", "lowest DSCR, gross (x)"),
    ("highest_leverage", "highest total debt / EBITDA (x)"),
)


def lowest_liquidity(points: tuple[liquidity.Checkpoint, ...]) -> liquidity.Checkpoint:
    """The checkpoint with the least cash plus undrawn capacity (the earliest on a tie)."""
    return min(points, key=lambda p: (p.cash_after + p.capacity_left, p.when))


def column(con: duckdb.DuckDBPyConnection, cik: int, cutoff: date, b: metrics.RunBundle,
           table: str | Path = seasonality.TABLE, instruments: str = maturities.INSTRUMENTS,
           adjustments: str | Path = covenants.ADJUSTMENTS,
           policy: tuple[metrics.MetricDef, ...] | None = None) -> Column:  # fmt: skip
    policy = metrics.read_policy() if policy is None else policy
    s = liquidity.schedule(con, cik, cutoff, b, table, instruments)
    c = coverage.coverage(con, cik, s, adjustments)
    years = b.years()
    annual = min(years, key=lambda y: (b.forecast[("VALVE", "liquidity", y)], y))
    low = lowest_liquidity(s.checkpoints)
    gap, peak = s.first_gap, s.peak_draw
    deepest = max(s.checkpoints, key=lambda p: (p.gap, -p.when.toordinal()))
    needs = [p for p in s.payments if p.residual_need > 0]
    t = c.tightest
    dscr = [(y.dscr.value, y.fiscal_year) for y in cfads.forecast_years(b, policy)
            if y.dscr is not None and y.dscr.value is not None]  # fmt: skip
    lev = [(m.value, m.fiscal_year) for m in metrics.forecast_metrics(b, policy)
           if m.metric_id == LEVERAGE and m.value is not None]  # fmt: skip
    lowest = min(dscr, key=lambda v: (v[0], v[1])) if dscr else None
    highest = max(lev, key=lambda v: (v[0], -v[1])) if lev else None
    values = {
        "min_liquidity_annual": (b.forecast[("VALVE", "liquidity", annual)], f"FY{annual}"),
        "min_liquidity_quarterly": (low.cash_after + low.capacity_left, f"{low.when} ({low.event})"),
        "first_gap": (gap.gap, f"{gap.when} ({gap.event})") if gap else (None, ""),
        "largest_gap": (deepest.gap, f"{deepest.when} ({deepest.event})") if deepest.gap > 0 else (None, ""),
        "peak_draw": (peak.draws, f"{peak.when} ({peak.event})"),
        "refinancing_need": (sum(p.residual_need for p in needs), ", ".join(str(p.when) for p in needs)) if needs
        else (None, ""),
        "tightest_covenant": (t.ratio, f"four quarters to {t.end}, {t.outcome}"),
        "lowest_dscr": (lowest[0], f"FY{lowest[1]}") if lowest else (None, ""),
        "highest_leverage": (highest[0], f"FY{highest[1]}") if highest else (None, ""),
    }  # fmt: skip
    measures = tuple(Measure(k, label, *values[k]) for k, label in ROWS)
    return Column(b.run_id, b.scenario, b.validation, s.label, measures, s.passed and liquidity.compare(s).passed)


def change(base: Measure, other: Measure) -> float | None:
    """The named run less the base; a missing gap or need counts as zero, other missing values give none; the first
    gap has none (NO_CHANGE)."""
    if base.key in NO_CHANGE:
        return None
    zero = base.key in ("largest_gap", "refinancing_need")
    a = base.value if base.value is not None else (0.0 if zero else None)
    b = other.value if other.value is not None else (0.0 if zero else None)
    return None if a is None or b is None else b - a
