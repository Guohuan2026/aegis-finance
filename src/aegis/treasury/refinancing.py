"""Refinancing at stressed coupons: the added interest and its effect on coverage (M3 increment 4, slice 4d-ii;
CC10, D-087).

The quarterly schedule (§18.2) refinances each maturing note at the run's own coupon, in the run's share. This table
asks what the refinanced notes would cost at a higher coupon and what that does to the Section 5.03 test, year by
year, holding everything else in the run:

- **Exposure.** For each fiscal year, the refinanced principal weighted by the part of the year it is outstanding
  (from the maturity date, a 365-day year, as the schedule accrues), and the run's interest on it.
- **Stress.** Each added spread (basis points over the run's coupon) adds exposure x spread of interest. The
  covenant's PTI adds net interest back (§17.2), so only CIE rises: the stressed ratio is PTI / (CIE + added).
- **Breakeven.** The added spread at which refinancing alone would bring the year's four-quarter ratio to 2.0:
  (PTI / 2 - CIE) / exposure; none when nothing is refinanced yet, zero or less when the year already fails.

PTI and CIE are the four quarters to each December 31 from the rolling covenant (§18.4). Modelled estimates, never a
compliance conclusion.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from aegis.treasury import coverage, liquidity

SPREADS_BP = (100, 200, 300)  # D-087: round steps over the run's coupon
NOT_NOTES = ("bank borrowings", "commercial paper and revolver draws")


@dataclass(frozen=True)
class Refinanced:
    instrument: str
    when: date
    principal: float  # $m refinanced
    coupon: float  # the run's coupon for that year


@dataclass(frozen=True)
class Year:
    fiscal_year: int
    exposure: float  # $m-years of refinanced principal outstanding in the year
    run_interest: float  # $m, the run's interest on it
    pti: float
    cie: float
    added: dict[int, float]  # spread bp -> added interest, $m

    def ratio(self, bp: int = 0) -> float | None:
        cie = self.cie + (self.added[bp] if bp else 0.0)
        return self.pti / cie if cie > 0 else None

    @property
    def breakeven_bp(self) -> float | None:
        if self.exposure <= 0:
            return None
        return (self.pti / coverage.THRESHOLD - self.cie) / self.exposure * 10_000


def refinanced(s: liquidity.Schedule) -> tuple[Refinanced, ...]:
    """The notes the run refinances, at the run's coupon for each maturity's year."""
    a = liquidity.read_assumptions(s.run)
    first = s.run.years()[0]
    return tuple(Refinanced(p.instrument, p.when, p.refinanced, a["refinance_coupon"][p.when.year - first])
                 for p in s.payments if p.instrument not in NOT_NOTES and p.refinanced > 0)  # fmt: skip


def outstanding(r: Refinanced, year: int) -> float:
    """The part of fiscal year `year` the refinanced note is outstanding (a 365-day year from its maturity)."""
    if year < r.when.year:
        return 0.0
    if year > r.when.year:
        return 1.0
    return (date(year, 12, 31) - r.when).days / 365


def table(s: liquidity.Schedule, c: coverage.Coverage, spreads: tuple[int, ...] = SPREADS_BP) -> tuple[Year, ...]:
    notes = refinanced(s)
    windows = {w.end: w for w in c.windows}
    out = []
    for y in s.run.years():
        w = windows.get(date(y, 12, 31))
        if w is None:
            continue
        exposure = sum(r.principal * outstanding(r, y) for r in notes)
        interest = sum(r.principal * outstanding(r, y) * r.coupon for r in notes)
        out.append(Year(y, exposure, interest, w.pti, w.cie, {bp: exposure * bp / 10_000 for bp in spreads}))
    return tuple(out)
