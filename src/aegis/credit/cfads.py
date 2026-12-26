"""Corporate CFADS and the debt service coverage ratio (M3 increment 2, slice 2d-i; Codex GG4 amend A, JJ, D-071).

Corporate CFADS = CFO + cash interest included in CFO - capex: cash available for debt service before any
distribution, for a whole company (not a project-finance measure). Debt service = cash interest + the gross principal
scheduled for the year, before refinancing or rollover; DSCR = CFADS / debt service (JJ5: gross, the only ratio).

- History (JJ2, JJ3): cash interest is the supplemental "interest paid" line (net of capitalized interest); the
  principal is the company's own tagged long-term debt maturity schedule at the prior year end ("due in the next twelve
  months"), read from the latest 10-K available at the cutoff that reports it for that date. The balance-sheet current
  portion is not used: it is a net carrying amount that includes finance leases. Short-term borrowings roll and are
  shown as a memo (the opening balance); finance leases are outside the tagged schedule. Actual long-term issuance and
  repayment are memo lines (refinancing), never part of the ratio.
- Forecast (JJ4): from the verified base run (`metrics.resolve_run`), cash interest is the modelled interest expense
  (notes + short-term; an accrual, a proxy for cash), and the principal is the engine's gross principal due, which
  also includes bank borrowings, commercial paper and revolver amounts when due, a broader scope than history. The
  part refinanced or rolled and the rest are memo lines.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import duckdb

from aegis.credit import metrics, quarterly
from aegis.model import history as hist

SCHEDULE_CONCEPT = "LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths"
FAMILY = "cfads"
ANNUAL_FORMS = ("10-K", "10-K/A")
MILLION = Decimal(1_000_000)
LABEL = "corporate CFADS (not project finance)"
FORECAST_SOURCE = "the engine's gross principal due (notes, bank, CP and revolver when due)"
INTEREST_PROXY = "modelled interest expense, an accrual used as a proxy for cash interest"


@dataclass(frozen=True)
class Schedule:
    principal: float  # $ millions due in the twelve months after `as_of`
    as_of: date  # the prior fiscal year end the schedule is stated at
    accession: str
    notes: tuple[str, ...]


@dataclass(frozen=True)
class CfadsYear:
    fiscal_year: int
    basis: str  # metrics.HISTORY or "modelled, run <id>"
    cfo: float
    interest: float | None  # cash interest, positive
    capex: float  # negative
    cfads: float | None
    principal: float | None  # gross scheduled principal, positive
    debt_service: float | None
    dscr: metrics.MetricValue
    memo: dict[str, float | None]  # refinancing and short-term lines, $ millions, signed as reported
    source: str  # where the principal comes from
    notes: tuple[str, ...]


def cfads_policy(policy: tuple[metrics.MetricDef, ...]) -> tuple[metrics.MetricDef, ...]:
    out = tuple(m for m in policy if m.family == FAMILY)
    if not out:
        raise ValueError(f"the metric policy has no {FAMILY} rows")
    return out


def schedule(con: duckdb.DuckDBPyConnection, cik: int, prior_end: date, cutoff: date) -> Schedule | None:
    """The principal the tagged maturity schedule shows as due in the twelve months after `prior_end` (within a week
    of it, for 52/53-week years), from the latest annual filing available at the cutoff that reports it."""
    eligible = {a: f for a, f in quarterly.eligible_filings(con, cik, cutoff).items() if f.form in ANNUAL_FORMS}
    if not eligible:
        return None
    rows = con.execute(
        f"""SELECT accession, period_end, value FROM fact
            WHERE cik = ? AND taxonomy = 'us-gaap' AND unit = 'USD' AND concept = ? AND period_start IS NULL
              AND period_end BETWEEN ? AND ? AND accession IN ({", ".join("?" * len(eligible))})""",
        [cik, SCHEDULE_CONCEPT, prior_end - timedelta(days=7), prior_end + timedelta(days=7), *eligible],
    ).fetchall()
    if not rows:
        return None
    rows.sort(key=lambda r: (eligible[r[0]].available_at, r[0]))
    accession, end, value = rows[-1]
    notes = []
    if len({r[1] for r in rows}) > 1 or any(r[1] != end for r in rows):
        notes.append(f"schedule dates {sorted({str(r[1]) for r in rows})} near {prior_end}; used {end}")
    others = sorted({(r[0], r[2]) for r in rows if r[2] != value})
    if others:
        notes.append(f"earlier filings state {', '.join(f'{v / MILLION:.3f} ({a})' for a, v in others)}; "
                     f"used {value / MILLION:.3f} from {accession}, the latest available")  # fmt: skip
    return Schedule(float(value / MILLION), end, accession, tuple(notes))


def _year(fy: int, basis: str, cfo: float, interest: float | None, capex: float, principal: float | None,
          memo: dict[str, float | None], source: str, notes: list[str],
          policy: tuple[metrics.MetricDef, ...]) -> CfadsYear:  # fmt: skip
    cfads = None if interest is None else cfo + interest + capex
    service = None if interest is None or principal is None else interest + principal
    comp = {k: v for k, v in (("cfads", cfads), ("debt_service", service)) if v is not None}
    (dscr,) = metrics.ratios(comp, policy, basis, fy)
    return CfadsYear(fy, basis, cfo, interest, capex, cfads, principal, service, dscr, memo, source, tuple(notes))


def history_years(con: duckdb.DuckDBPyConnection, h: hist.History,
                  policy: tuple[metrics.MetricDef, ...]) -> tuple[CfadsYear, ...]:  # fmt: skip
    """Corporate CFADS and DSCR for each approved history year (JJ2, JJ3)."""
    policy = cfads_policy(policy)
    out = []
    for y in h.years:
        notes = []
        interest = h.value("interest_paid", y)
        if interest is None:
            notes.append(f"FY{y}: no interest paid is reported, so CFADS and DSCR are not available")
        prior_end = h.period_end.get(y - 1) or h.period_end[y] - timedelta(days=365)
        s = schedule(con, h.cik, prior_end, h.as_of)
        if s is None:
            source = f"no tagged maturity schedule at {prior_end} in a 10-K available at {h.as_of}"
            notes.append(f"FY{y}: {source}, so debt service and DSCR are not available")
        else:
            source = f"maturity schedule at {s.as_of}, {s.accession}"
            notes += [f"FY{y}: {n}" for n in s.notes]
        memo = {"ltd_issued": h.value("ltd_issued", y), "ltd_repaid": h.value("ltd_repaid", y),
                "opening_short_term_debt": h.value("short_term_debt", y - 1)}  # fmt: skip
        out.append(_year(y, metrics.HISTORY, h.require("cfo", y), interest, h.require("capex", y),
                         None if s is None else s.principal, memo, source, notes, policy))  # fmt: skip
    return tuple(out)


def forecast_years(b: metrics.RunBundle, policy: tuple[metrics.MetricDef, ...]) -> tuple[CfadsYear, ...]:
    """Corporate CFADS and DSCR for each modelled year of the verified run (JJ4)."""
    policy = cfads_policy(policy)
    out = []
    for y in b.years():
        f = lambda group, line, y=y: b.forecast[(group, line, y)]  # noqa: E731
        interest = -(f("IS", "interest_expense_notes") + f("IS", "interest_expense_short_term"))
        gross, rolled = f("VALVE", "principal_due_gross"), f("VALVE", "refinanced_or_rolled")
        memo = {"ltd_issued": f("CF", "ltd_issued"), "ltd_repaid": f("CF", "ltd_repaid"),
                "refinanced_or_rolled": rolled, "not_refinanced": f("VALVE", "debt_due")}  # fmt: skip
        out.append(_year(y, b.basis, f("CF", "cfo"), interest, f("CF", "capex"), gross, memo, FORECAST_SOURCE, [],
                         policy))  # fmt: skip
    return tuple(out)
