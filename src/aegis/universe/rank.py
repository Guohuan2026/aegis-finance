"""The universe selection rule (D-131, Codex GGG; details D-132, Codex HHH), frozen before any screening.

Candidates come from SEC's as-filed Financial Statement Data Sets (`fsds.py`): FY2025 revenue from 10-Ks, with SIC
and business address as EDGAR held them when the latest 10-K was filed. FY2025 is the fiscal year whose end,
rounded to the nearest month end as the data sets round it, falls in 2025. Each candidate is then verified from its
own submissions index (every page): three fiscal years of 10-Ks usable by the cutoff, the latest ending within 15
months of it. A filing is usable from the first market close at or after its acceptance (D-022); the cutoff is the
close on or before 2026-11-28, i.e. the 2026-11-27 early close at 13:00 ET.

The ranked list rotates across SIC groups, largest revenue first, so that no group holds more than a third of any
list that can be released: the 30 primary candidates (cap 10), then 40, 50, 60 and 70 with each reserve batch of 10
(caps 13, 16, 20, 23). Design v2 (D-221), Guohuan's amendment after G4 failed under v1, continues the same rule to
170: the first 70 are unchanged and places 71-170 are one extension batch, released whole (cap 56). `counted`
applies the same kind of cap to the admitted issuers that count toward G4.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta

from aegis import market_calendar

CUTOFF = date(2026, 11, 28)
CUTOFF_AT = market_calendar.cutoff_at(CUTOFF)
SETTLED = timedelta(days=10)  # a filing dated this long before the cutoff is usable by it at any time of day
FRESH_SINCE = date(2025, 8, 28)  # the latest 10-K's fiscal year must end within 15 months of the cutoff
REVENUE_YEAR = 2025
YEAR_DAYS = (340, 380)
CONCEPTS = (
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
)
PRIMARY = 30
BATCH = 10
RESERVE_BATCHES = 4
TOTAL = PRIMARY + BATCH * RESERVE_BATCHES
EXTENSION = 100  # design v2 only: one batch, released and judged whole, never extended again (D-221)
DESIGNS = {"v1": TOTAL, "v2": TOTAL + EXTENSION}
V1_BLOCKS = 2  # design v1's pool is closed at its two blocks, so its list is written the same again (BAE3)
COUNT_TOP, COUNT_FLOOR = 30, 20  # G4 counts between 20 and 30 admitted issuers (HHH5)
US_STATES = frozenset((  # the 50 states and DC
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS",
    "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC",
    "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
))  # fmt: skip
GROUPS = (  # operating SIC divisions; wholesale and retail trade form one group (HHH3)
    ("A agriculture", 100, 999),
    ("B mining", 1000, 1499),
    ("C construction", 1500, 1799),
    ("D manufacturing", 2000, 3999),
    ("E transport, communications, utilities", 4000, 4999),
    ("F-G trade", 5000, 5999),
    ("I services", 7000, 8999),
)
NOT_OPERATING = frozenset({8880, 8888})  # depositary receipts, foreign governments
UNVERIFIED = "not verified yet"


@dataclass(frozen=True)
class Revenue:
    concept: str
    value: int
    year_end: date  # the period end rounded to the nearest month end
    accn: str
    filed: date


@dataclass(frozen=True)
class Candidate:
    cik: int
    name: str
    sic: int | None = None
    state: str = ""  # business address state, "" when outside the US
    group: str = ""
    revenue: Revenue | None = None  # the ranking value
    excluded: str = ""  # the first failed check; empty when eligible
    pending: str = ""  # why it is not verified yet (not in the pool, not downloaded, older pages needed)


@dataclass(frozen=True)
class Ranked:
    position: int
    tier: str  # "primary", "reserve 1" .. "reserve 4", or design v2's "extension 1"
    candidate: Candidate


def month_end(day: date) -> date:
    """The nearest month end, as SEC's data sets round period ends (a tie goes to the later one)."""
    this = date(day.year, day.month, calendar.monthrange(day.year, day.month)[1])
    last = day.replace(day=1) - timedelta(days=1)
    return this if (this - day) <= (day - last) else last


def group_of(sic: int) -> str | None:
    for name, lo, hi in GROUPS:
        if lo <= sic <= hi and sic not in NOT_OPERATING:
            return name
    return None


def screen(cik: int, name: str, sic: int | None, country: str, state: str, revenue: Revenue | None) -> Candidate:
    """The as-filed checks: an operating nonfinancial SIC, a US business address, FY2025 revenue (HHH2, HHH3)."""
    if sic is None:
        return Candidate(cik, name, excluded="no SIC code")
    if 6000 <= sic <= 6799:
        return Candidate(cik, name, sic, excluded=f"financial (SIC {sic})")
    group = group_of(sic)
    if group is None:
        return Candidate(cik, name, sic, excluded=f"not an operating SIC group (SIC {sic})")
    if country != "US" or state not in US_STATES:
        return Candidate(cik, name, sic, group=group, excluded=f"business address outside the US ({country} {state})")
    if revenue is None:
        return Candidate(cik, name, sic, state, group, excluded=f"no FY{REVENUE_YEAR} revenue")
    return Candidate(cik, name, sic, state, group, revenue, pending=UNVERIFIED)


def _accepted(text: str | None) -> datetime | None:
    """EDGAR's acceptanceDateTime in the submissions index is UTC (D-022)."""
    if not text:
        return None
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def usable(accepted: datetime | None, filed: date) -> bool:
    """A filing counts by the cutoff (D-022): its first usable close, from acceptance or else the filing date. One
    dated ten days or more before the cutoff is usable whatever its time of day (older indexes reach back before the
    market calendar's first year, 2000)."""
    if filed <= CUTOFF - SETTLED:
        return True
    return market_calendar.available_at(accepted, filed)[0] <= CUTOFF_AT


def filings(pages: list[dict]) -> dict[str, dict]:
    """Accession -> filing row, from the submissions index and its older pages (each holds columnar lists)."""
    out = {}
    for page in pages:
        cols = page.get("filings", {}).get("recent", page)
        keys = [k for k in cols if isinstance(cols[k], list)]
        for values in zip(*(cols[k] for k in keys), strict=True):
            row = dict(zip(keys, values, strict=True))
            out[row["accessionNumber"]] = row
    return out


def older_pages(submissions: dict) -> list[str]:
    return [f["name"] for f in submissions.get("filings", {}).get("files", [])]


@dataclass(frozen=True)
class TenK:
    accession: str
    year_end: date  # the report date EDGAR gives the filing
    filed: date
    accepted: datetime | None


def ten_ks(pages: list[dict]) -> list[TenK]:
    """One 10-K per fiscal year, usable by the cutoff, newest year first: for a year filed twice, the later one."""
    best: dict[date, TenK] = {}
    for accession, r in filings(pages).items():
        if not (r.get("form") == "10-K" and r.get("reportDate") and r.get("filingDate")):
            continue
        k = TenK(accession, date.fromisoformat(r["reportDate"]), date.fromisoformat(r["filingDate"]),
                 _accepted(r.get("acceptanceDateTime")))  # fmt: skip
        if not usable(k.accepted, k.filed):
            continue
        old = best.get(k.year_end)
        if old is None or (k.filed, k.accession) > (old.filed, old.accession):
            best[k.year_end] = k
    return [best[y] for y in sorted(best, reverse=True)]


def ten_k_years(pages: list[dict]) -> list[date]:
    """The fiscal-year ends (report dates) of 10-Ks usable by the cutoff, newest first."""
    return [k.year_end for k in ten_ks(pages)]


def verify(prelim: Candidate, submissions: dict | None, pages: dict[str, dict] | None = None) -> Candidate:
    """The candidate checked against its own submissions index; older pages must be read before excluding (HHH2)."""
    if prelim.excluded:
        return prelim
    if submissions is None:
        return replace(prelim, pending="submissions not downloaded")
    pages = pages or {}
    years = ten_k_years([submissions, *pages.values()])
    if len(years) < 3:
        if missing := [n for n in older_pages(submissions) if n not in pages]:
            return replace(prelim, pending=f"older submissions pages needed: {', '.join(missing)}")
        return replace(prelim, excluded=f"fewer than 3 10-K fiscal years by the cutoff ({len(years)})")
    if years[0] < FRESH_SINCE:
        return replace(prelim, excluded=f"stale: latest 10-K fiscal year ends {years[0]} (before {FRESH_SINCE})")
    return replace(prelim, pending="")


def category(reason: str) -> str:
    """An exclusion reason without its particulars, for counting."""
    return reason.split(" (")[0]


def _cap(position: int) -> int:
    """The most of one group allowed in the releasable list that `position` (1-based) belongs to (HHH4)."""
    if position <= PRIMARY:
        size = PRIMARY
    elif position <= TOTAL:
        size = PRIMARY + BATCH * -(-(position - PRIMARY) // BATCH)
    else:  # past 170 the preliminary order only lines up spare candidates, in steps of ten
        size = DESIGNS["v2"] + BATCH * max(0, -(-(position - DESIGNS["v2"]) // BATCH))
    return size // 3


def _tier(position: int) -> str:
    if position <= PRIMARY:
        return "primary"
    if position <= TOTAL:
        return f"reserve {-(-(position - PRIMARY) // BATCH)}"
    return "extension 1" if position <= DESIGNS["v2"] else "not released"


def rank(candidates: list[Candidate], total: int = TOTAL) -> list[Ranked]:
    """Rounds over the groups, largest first (then by CIK), under the one-third cap of each releasable list. A
    pending candidate holds its place with its as-filed revenue until it is verified."""
    queues: dict[str, list[Candidate]] = defaultdict(list)
    for c in candidates:
        if not c.excluded:
            queues[c.group].append(c)
    for q in queues.values():
        q.sort(key=lambda c: (-c.revenue.value, c.cik))
    out: list[Ranked] = []
    count: dict[str, int] = defaultdict(int)
    while len(out) < total:
        heads = sorted((q[0] for q in queues.values() if q), key=lambda c: (-c.revenue.value, c.cik))
        placed = False
        for c in heads:
            position = len(out) + 1
            if position > total:
                break
            if count[c.group] + 1 > _cap(position):
                continue
            out.append(Ranked(position, _tier(position), c))
            count[c.group] += 1
            queues[c.group].pop(0)
            placed = True
        if not placed:
            break  # no group can take the next position: the list stops short
    return out


def counted(admitted: list[Ranked], top: int = COUNT_TOP, floor: int = COUNT_FLOOR) -> list[Ranked]:
    """The admitted issuers that count toward G4 (HHH5, amended): for n from min(top, admitted) down to floor, the
    highest-ranked within a cap of n // 3 per group; the first n that can be filled. Empty when none can."""
    ordered = sorted(admitted, key=lambda r: r.position)
    for n in range(min(top, len(ordered)), floor - 1, -1):
        per: dict[str, int] = defaultdict(int)
        kept = []
        for r in ordered:
            if per[r.candidate.group] < n // 3:
                per[r.candidate.group] += 1
                kept.append(r)
        if len(kept) >= n:
            return kept[:n]
    return []
