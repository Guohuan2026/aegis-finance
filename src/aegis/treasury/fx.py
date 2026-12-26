"""Currency translation sensitivity on revenue (M4 slice 4d; Codex KKK, OOO; D-152).

Foreign revenue comes from the filer's own geographic revenue facts on ``srt:StatementGeographicalAxis`` (one
axis, nothing else), matched to the slice-4a revenue value by concept, entity, period and USD (OOO1):

* total revenue less the ``country:US`` member; or the ``us-gaap:NonUsMember`` fact; when both exist they must
  agree within the facts' rounding, else the figure is unavailable as a conflict; overlapping regions are never
  summed; a member tagged more than once gives its most precise value, or none when its facts disagree or one is nil;
* a result below zero or above revenue is flagged and unavailable;
* otherwise unavailable, with its reason: regions that straddle the United States, a partial outside region, or
  members on another concept than the revenue total.

Each move is a change in the dollars received per unit of foreign currency, applied in full to non-US revenue
(OOO2): an illustrative proxy, since geography alone cannot show which revenue is earned in which currency, and
never a bound. Translation only: no hedges, cost offset or pricing response; revenue only, never set beside
earnings (OOO3). A sensitivity, not a forecast.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from aegis.qa import footing
from aegis.treasury import funding as tfu
from aegis.treasury.inputs import USD, Extract

AXIS = "srt:StatementGeographicalAxis"
US = "country:US"
NON_US = "us-gaap:NonUsMember"
MOVES_PCT = (-10, -20, 10)
LABEL = ("translation sensitivity on revenue only: non-US revenue translated in full, an illustrative proxy (not a "
         "bound); move = change in USD per unit of foreign currency; no hedges, cost offset or pricing response; "
         "not a forecast")  # fmt: skip


@dataclass(frozen=True)
class Geography:
    """The filer's own fiscal-year geographic revenue facts on the revenue concept: member -> value."""

    concept: str
    members: dict[str, tuple[Decimal | None, int | None]]  # member -> (value, decimals)
    other_concepts: tuple[str, ...] = ()
    conflicts: dict[str, str] = field(default_factory=dict)  # member -> why its facts give no one value


@dataclass
class FX:
    figures: dict[str, tfu.Figure] = field(default_factory=dict)

    def __getitem__(self, name: str) -> tfu.Figure:
        return self.figures[name]

    def add(self, f: tfu.Figure) -> tfu.Figure:
        self.figures[f.name] = f
        return f


def geography(filing, got: Extract) -> Geography | None:
    """The geographic revenue members for the period and concept of 4a's revenue value (None without one)."""
    rev = got.get("revenue")
    if not tfu._usable(rev):
        return None
    tagged: dict[str, list] = defaultdict(list)
    elsewhere: set[str] = set()
    for fact in filing.facts:
        if (len(fact.dims) != 1 or fact.dims[0][0] != AXIS or fact.unit != USD
                or (fact.start, fact.end) != (rev.start, rev.end)
                or (got.entity and fact.entity != got.entity)):  # fmt: skip
            continue
        if fact.concept == rev.concept:
            tagged[fact.dims[0][1]].append(fact)  # a nil one too: beside a number it contradicts it (Codex BAS1)
        elif "Revenue" in fact.concept and fact.value is not None:
            elsewhere.add(fact.concept)
    members, conflicts = {}, {}
    for member, facts in tagged.items():  # tagged more than once: the most precise, as for every other figure (D-238)
        best = footing._Index.merge(facts)
        if isinstance(best, str):
            members[member], conflicts[member] = (None, None), best
        else:
            members[member] = (best.point, max((f.decimals for f in facts), key=lambda d: 10**9 if d is None else d))
    return Geography(rev.concept, members, tuple(sorted(elsewhere)), conflicts)


def fx(got: Extract, geo: Geography | None) -> FX:
    out = FX()
    rev = got.get("revenue")
    total = out.add(tfu.Figure("revenue", rev.value, source=tfu._src(rev)) if tfu._usable(rev) else
                    tfu.Figure("revenue", None, why=tfu._why(rev, "revenue")))  # fmt: skip
    if not total.available:
        foreign = out.add(tfu.Figure("foreign_revenue", None, why=total.why))
    elif geo is None or not geo.members:
        why = "no geographic revenue member on the revenue concept"
        if geo is not None and geo.other_concepts:
            why += f" (members exist only on {', '.join(c.split(':')[-1] for c in geo.other_concepts)})"
        foreign = out.add(tfu.Figure("foreign_revenue", None, why=why))
    else:
        foreign = out.add(_foreign(total, rev, geo))
    if foreign.available and total.value > 0:
        out.add(tfu.Figure("foreign_share", foreign.value / total.value, source="foreign revenue / revenue"))
    else:
        out.add(tfu.Figure("foreign_share", None, why=foreign.why or "revenue is not positive"))
    for move in MOVES_PCT:
        tag = f"{'+' if move > 0 else '-'}{abs(move)}pct"
        if foreign.available:
            change = out.add(tfu.Figure(f"revenue_change_{tag}", foreign.value * Decimal(move) / 100 or Decimal(0),
                                        source=f"foreign revenue {foreign.value} x {move}% (USD per unit of "
                                        f"foreign currency {'up' if move > 0 else 'down'} {abs(move)}%); "
                                        f"{foreign.source}", proxy=True))  # fmt: skip
            out.add(tfu.Figure(f"revenue_change_share_{tag}", change.value / total.value if total.value > 0 else None,
                               source="change / revenue",
                               why="" if total.value > 0 else "revenue is not positive"))  # fmt: skip
        else:
            for name in ("revenue_change", "revenue_change_share"):
                out.add(tfu.Figure(f"{name}_{tag}", None, why=foreign.why))
    return out


def _tolerance(*decimals: int | None) -> Decimal:
    """Half a unit of the coarser rounding, for each fact: their combined rounding (None = exact)."""
    return sum((Decimal(10) ** -d / 2 for d in decimals if d is not None), Decimal(0))


def _foreign(total: tfu.Figure, rev, geo: Geography) -> tfu.Figure:
    """Non-US revenue from the US member or the non-US member, which must agree when both exist (OOO1)."""
    concept = geo.concept.split(":")[-1]
    for member in (US, NON_US):
        if member in geo.conflicts:
            return tfu.Figure("foreign_revenue", None, why=f"{member} ({concept}): {geo.conflicts[member]}")
    by_us = by_non_us = None
    if US in geo.members:
        us, us_dec = geo.members[US]
        by_us = total.value - us
    if NON_US in geo.members:
        non_us, non_us_dec = geo.members[NON_US]
        by_non_us = non_us
    if by_us is not None and by_non_us is not None:
        gap = abs(by_us - by_non_us)
        if gap > _tolerance(rev.decimals, us_dec, non_us_dec):
            return tfu.Figure("foreign_revenue", None, why=f"conflict: revenue {total.value} less {US} {us} = "
                              f"{by_us}, but {NON_US} = {non_us} ({concept}); the members overlap or leave a "
                              "rest")  # fmt: skip
        source = f"revenue {total.value} less {US} {us}, agreeing with {NON_US} {non_us} ({concept})"
        value = by_us
    elif by_us is not None:
        source, value = f"revenue {total.value} less {US} {us} ({concept})", by_us
    elif by_non_us is not None:
        source, value = f"{NON_US} {non_us} ({concept})", by_non_us
    else:
        named = ", ".join(m.split(":")[-1] for m in sorted(geo.members))
        return tfu.Figure("foreign_revenue", None, why=f"no {US} or {NON_US} member; the members ({named}) "
                          "straddle or only partly cover the non-US business")  # fmt: skip
    if value < 0 or value > total.value:
        return tfu.Figure("foreign_revenue", None, why=f"out of range: {value} is outside 0 to revenue ({source})")
    return tfu.Figure("foreign_revenue", value, source=source)


CSV_FIELDS = ["cik", "name", "accession", "fiscal_year_end", "map_sha256", "label", "figure", "value", "available",
              "proxy", "source", "why"]  # fmt: skip


def csv_rows(cik: int, name: str, got: Extract, r: FX) -> list[dict[str, str]]:
    """One row per figure with availability, source and reason (OOO4)."""

    def fmt(x: tfu.Figure) -> str:
        if x.value is None:
            return ""
        return str(round(x.value, 0 if x.name in ("revenue", "foreign_revenue")
                         or (x.name.startswith("revenue_change_") and "share" not in x.name) else 4))  # fmt: skip

    return [{"cik": str(cik), "name": name, "accession": got.accession, "fiscal_year_end": str(got.fiscal_year_end),
             "map_sha256": got.map_sha256, "label": LABEL, "figure": x.name, "value": fmt(x),
             "available": "yes" if x.available else "no", "proxy": "yes" if x.proxy else "", "source": x.source,
             "why": x.why} for x in r.figures.values()]  # fmt: skip
