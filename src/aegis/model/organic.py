"""Revenue growth without the disclosed acquisition effect, for the mechanical growth basis
(M2 increment 2; R22, D-035).

The perimeter bridge (`aegis.perimeter`, D-028) reads the cited perimeter events and MD&A contributions
that the model's date allows (filings accepted by the close of D) and labels each year-on-year
comparison:
- `disclosed`: the filing quantifies the net M&A effect, so organic growth = growth - that effect;
- `no_event` or `no_revenue_perimeter_change`: nothing touches revenue, so organic growth = growth;
- `not_disclosed`: an acquisition or divestiture touches revenue, but the filing quantifies no effect,
  so organic growth is unavailable: "not disclosed" is not "zero" (L46; Codex, J11 in D-039).
Any other status (for example, a comparison under review) leaves the year undefined too. The
mechanical set's mixed-basis average (`aegis.model.drivers`) uses reported growth for a not_disclosed
year and says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import duckdb

from aegis import perimeter
from aegis.model.history import History
from aegis.standardize import statements as st

UNADJUSTED = ("no_event", "no_revenue_perimeter_change")  # organic growth = reported growth
ADJUSTABLE = ("disclosed", *UNADJUSTED)  # the statuses with an organic growth figure


@dataclass(frozen=True)
class OrganicGrowth:
    adjustment: dict[int, float]  # fiscal year -> net M&A effect to subtract (0.01 = 1 point; ADJUSTABLE years)
    status: dict[int, str]  # fiscal year -> the bridge's status for the comparison ending that year
    source: dict[int, str]  # fiscal year -> the filing that prints the contribution (disclosed years)
    approximate: dict[int, bool]  # fiscal year -> whether the filing says "approximately" (disclosed years)

    def not_disclosed(self, years) -> list[int]:
        return [y for y in years if self.status.get(y) == "not_disclosed"]


def load(con: duckdb.DuckDBPyConnection, history: History, events_path: str | Path,
         contributions_path: str | Path) -> OrganicGrowth:  # fmt: skip
    """The disclosed acquisition effect for each history year, as the model's date allows."""
    basis = st.Basis("as_of", history.as_of)
    std = st.standardize(con, history.cik, basis)
    events = perimeter.read_events(events_path)
    contributions = perimeter.read_contributions(contributions_path)
    events, contributions = events[events.cik == history.cik], contributions[contributions.cik == history.cik]
    available = perimeter.availability(con, set(events.accession) | set(contributions.accession))
    flagged = perimeter.flags(perimeter.select(events, ["event_id"], basis, available), std)
    chosen = perimeter.select(contributions, ["fiscal_year", "period", "scope"], basis, available)
    bridge = perimeter.growth_bridge(flagged, chosen, std)
    adjustment, status, source, approximate = {}, {}, {}, {}
    for r in bridge.itertuples(index=False):
        year = int(r.to_year)
        if year not in history.years:
            continue
        status[year] = r.status
        if r.status == "disclosed":
            adjustment[year] = float(r.contribution_pp) / 100
            source[year], approximate[year] = r.contribution_accession, bool(r.approximate)
        elif r.status in UNADJUSTED:
            adjustment[year] = 0.0
    return OrganicGrowth(adjustment, status, source, approximate)
