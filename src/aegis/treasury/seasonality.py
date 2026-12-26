"""Historical quarterly shares for the quarterly liquidity schedule (M3 increment 3, slice 3a; Codex LL1-LL3, LL7,
D-074).

For each allocated cash-flow line (LL2 amend A: CFO before cash interest, capex, dividends, repurchases), each of the
latest five complete fiscal years whose filings are available at the cutoff (LL3) is split into quarters from the
companies' own year-to-date columns: Q1 = three months, Q2 = six months - three, Q3 = nine months - six, Q4 = the
10-K's fiscal year - nine months. Each column is the value first reported (the earliest filing available at the
cutoff that reports it), read through the concept map in its priority order, filing by filing.

The quarters sum to the year by construction, so that sum validates nothing (LL3). The basis check is separate: every
column's first report is compared with the latest report of the same period available at the cutoff (a later 10-Q's
comparative column, a later 10-K's prior years). A difference beyond display rounding means the period was restated:
that line-year is excluded and named. A column no later filing restates is "unchecked", which is not a pass. A year
whose full-year amount is zero has no shares for that line and is excluded and named too.

The proposal is the mean share of each quarter over the years kept, with each year's shares and the range beside it.
It becomes `data/curated/quarterly_seasonality.csv` only as a proposal: the rows are Guohuan's to approve under H9,
after a hand check of one complete year against the filings (LL7), and `require_approved` refuses the table until then.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb

from aegis.credit import quarterly
from aegis.qa.checks import display_unit
from aegis.standardize import statements as st

TABLE = Path("data/curated/quarterly_seasonality.csv")
YEARS = 5  # LL3: the latest five complete fiscal years available at the cutoff
MILLION = Decimal(1_000_000)
# allocated line -> (concept-map line, sign) terms; amounts keep the concept map's signs (capex and payouts negative)
LINES: dict[str, tuple[tuple[str, int], ...]] = {
    "cfo_before_interest": (("cfo", 1), ("interest_paid", 1)),
    "capex": (("capex", 1),),
    "dividends": (("dividends", 1),),
    "repurchases": (("buybacks", 1),),
}
# Judgment rows (Codex MM, approved by Guohuan, D-076): repurchases split by component, replacing the historical
# repurchases mean Guohuan did not approve (D-075). Program purchases fall in Q1 once their authorization is in effect
# (slice 3b applies that condition); offset purchases are spread evenly. Annual totals are the run's own.
JUDGMENT: dict[str, tuple[Decimal, ...]] = {
    "repurchases_program": (Decimal(1), Decimal(0), Decimal(0), Decimal(0)),
    "repurchases_offset": (Decimal("0.25"),) * 4,
}
JUDGMENT_SOURCE = ("judgment rule (Codex MM): program repurchases in Q1 once their authorization is in effect, offset "
                   "repurchases evenly; FY2027 onward, annual totals unchanged")  # fmt: skip
SUPERSEDED = {"repurchases": ("repurchases_program", "repurchases_offset")}  # historical line -> its replacements
ALLOCATED = ("cfo_before_interest", "capex", "dividends", "repurchases_program", "repurchases_offset")
COLUMNS = ("3m", "6m", "9m", "fy")
ANNUAL_DAYS = quarterly.ANNUAL_DAYS
YTD_QUARTERS = {1: "3m", 2: "6m", 3: "9m"}  # round(days / 91) of a year-to-date column
FIELDS = ("cik", "line", "q1", "q2", "q3", "q4", "years", "excluded", "cutoff", "source", "approved_by",
          "approved_in", "evidence")  # fmt: skip
SOURCE = "mean of first-reported year-to-date differences (Q4 = 10-K year - nine months); aegis liquidity seasonality"


@dataclass(frozen=True)
class Reading:
    """One concept-map line in one year-to-date column: its first report and the basis check against the latest."""

    line: str
    column: str
    start: date
    end: date
    value: Decimal  # $, first reported, in the concept map's sign
    accession: str  # the first-reporting filing
    status: str  # "pass" | "fail" (restated) | "unchecked" (no later report)
    detail: str


@dataclass(frozen=True)
class LineYear:
    line: str
    fiscal_year: int
    quarters: tuple[Decimal, ...] | None  # $, Q1..Q4; None when a column is missing
    shares: tuple[float, ...] | None  # None when excluded
    readings: tuple[Reading, ...]
    excluded: str  # "" when kept, else the reason


@dataclass(frozen=True)
class Proposal:
    line: str
    shares: tuple[float, ...]  # mean, Q1..Q4
    low: tuple[float, ...]
    high: tuple[float, ...]
    years: tuple[int, ...]  # kept
    excluded: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class Seasonality:
    cik: int
    cutoff: date
    fiscal_years: tuple[tuple[int, date, date], ...]  # (label, start, end), oldest first
    line_years: tuple[LineYear, ...]
    proposals: tuple[Proposal, ...]


def _per_filing(con, cik: int, eligible: dict[str, quarterly.Filing], cmap: dict) -> dict:
    """(concept-map line, start, end) -> {accession: value} with each filing's highest-priority concept."""
    wanted = {c for terms in LINES.values() for line, _ in terms for c, _ in cmap[line]}
    rows = con.execute(
        f"""SELECT accession, concept, period_start, period_end, value FROM fact
            WHERE cik = ? AND taxonomy = 'us-gaap' AND unit = 'USD' AND period_start IS NOT NULL
              AND concept IN ({", ".join("?" * len(wanted))})""",
        [cik, *sorted(wanted)],
    ).fetchall()
    facts = {(a, c, s, e): v for a, c, s, e, v in rows if a in eligible}
    out: dict = {}
    for line in {line for terms in LINES.values() for line, _ in terms}:
        for a, _concept, s, e in facts:
            key = (line, s, e)
            if a in out.get(key, {}):
                continue
            for concept, sign in cmap[line]:  # the filing's own highest-priority concept for the period
                v = facts.get((a, concept, s, e))
                if v is not None:
                    out.setdefault(key, {})[a] = v * sign
                    break
    return out


def _reading(line: str, column: str, s: date, e: date, reports: dict, eligible: dict) -> Reading | None:
    if not reports:
        return None
    order = sorted(reports, key=lambda a: (eligible[a].available_at, a))
    first, last = order[0], order[-1]
    if len(order) == 1:
        return Reading(line, column, s, e, reports[first], first, "unchecked", "no later filing reports the period")
    moved = reports[last] - reports[first]
    unit = display_unit([abs(reports[first]), abs(reports[last])])
    status = "fail" if abs(moved) > unit / 2 else "pass"
    detail = f"against {last}" + (f": restated by {moved / MILLION:,.3f}" if status == "fail" else "")
    return Reading(line, column, s, e, reports[first], first, status, detail)


def fiscal_years(con, cik: int, eligible: dict[str, quarterly.Filing]) -> list[tuple[int, date, date]]:
    """Complete fiscal years: a 10-K's annual operating cash flow period, oldest first."""
    annual = [a for a, f in eligible.items() if f.form.startswith("10-K")]
    if not annual:
        return []
    rows = con.execute(
        f"""SELECT DISTINCT period_start, period_end FROM fact
            WHERE cik = ? AND concept = 'NetCashProvidedByUsedInOperatingActivities' AND period_start IS NOT NULL
              AND accession IN ({", ".join("?" * len(annual))})""",
        [cik, *annual],
    ).fetchall()
    years = [(st.fiscal_year_label(e), s, e) for s, e in rows if ANNUAL_DAYS[0] <= (e - s).days <= ANNUAL_DAYS[1]]
    return sorted(years)


def seasonality(con: duckdb.DuckDBPyConnection, cik: int, cutoff: date, years: int = YEARS) -> Seasonality:
    eligible = quarterly.eligible_filings(con, cik, cutoff)
    cmap = st.load_concept_map()
    reports = _per_filing(con, cik, eligible, cmap)
    chosen = fiscal_years(con, cik, eligible)[-years:]
    if len(chosen) < years:
        raise ValueError(f"only {len(chosen)} complete fiscal years for CIK {cik} are available at {cutoff}")
    line_years = []
    for fy, s, e in chosen:
        ends = {"fy": e}
        for _, ss, ee in sorted(reports):
            n = round((ee - ss).days / 91)
            if ss == s and n in YTD_QUARTERS and ee < e:
                ends.setdefault(YTD_QUARTERS[n], ee)
        for name, terms in LINES.items():
            readings, cols = [], {}
            for column in COLUMNS:
                total = Decimal(0)
                for line, sign in terms:
                    end = ends.get(column)
                    r = (
                        None
                        if end is None
                        else _reading(line, column, s, end, reports.get((line, s, end), {}), eligible)
                    )
                    if r is None:
                        total = None
                        break
                    readings.append(r)
                    total += sign * r.value
                if total is None:
                    break
                cols[column] = total
            reasons = []
            if len(cols) < len(COLUMNS):
                missing = [c for c in COLUMNS if c not in cols]
                line_years.append(LineYear(name, fy, None, None, tuple(readings), f"no {missing[0]} column reported"))
                continue
            q = (cols["3m"], cols["6m"] - cols["3m"], cols["9m"] - cols["6m"], cols["fy"] - cols["9m"])
            restated = [f"{r.line} {r.column}" for r in readings if r.status == "fail"]
            if restated:
                reasons.append("restated: " + ", ".join(restated))
            if cols["fy"] == 0:
                reasons.append("the full-year amount is zero")
            shares = None if reasons else tuple(float(x / cols["fy"]) + 0.0 for x in q)  # + 0.0: no negative zero
            line_years.append(LineYear(name, fy, q, shares, tuple(readings), "; ".join(reasons)))
    proposals = []
    for name in LINES:
        mine = [ly for ly in line_years if ly.line == name]
        kept = [ly for ly in mine if ly.shares is not None]
        if not kept:
            raise ValueError(f"no fiscal year gives shares for {name}")
        cols = list(zip(*(ly.shares for ly in kept), strict=True))
        excluded = tuple((ly.fiscal_year, ly.excluded) for ly in mine if ly.shares is None)
        kept_years = tuple(ly.fiscal_year for ly in kept)
        mean, low, high = (tuple(f(c) for c in cols) for f in (lambda c: sum(c) / len(c), min, max))
        proposals.append(Proposal(name, mean, low, high, kept_years, excluded))
    return Seasonality(cik, cutoff, tuple(chosen), tuple(line_years), tuple(proposals))


def proposal_rows(s: Seasonality) -> list[dict[str, str]]:
    """The proposed table rows: shares to six decimals, Q4 the remainder so each row sums to exactly 1; unapproved."""
    rows = []
    for p in s.proposals:
        q = [round(x, 6) for x in p.shares[:3]]
        q.append(round(1 - sum(q), 6))
        rows.append({"cik": str(s.cik), "line": p.line, **{f"q{i + 1}": f"{x:.6f}" for i, x in enumerate(q)},
                     "years": " ".join(f"FY{y}" for y in p.years),
                     "excluded": "; ".join(f"FY{y}: {why}" for y, why in p.excluded), "cutoff": str(s.cutoff),
                     "source": SOURCE, "approved_by": "", "approved_in": "", "evidence": ""})  # fmt: skip
    return rows


@dataclass(frozen=True)
class Share:
    cik: int
    line: str
    shares: tuple[Decimal, ...]
    years: str
    cutoff: date
    approved_by: str
    approved_in: str
    evidence: str

    @property
    def approved(self) -> bool:
        return bool(self.approved_by and self.approved_in and self.evidence)


def read_table(path: str | Path = TABLE) -> tuple[Share, ...]:
    out, keys = [], set()
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(FIELDS)}")
        for r in reader:
            q = tuple(Decimal(r[f"q{i}"]) for i in range(1, 5))
            if r["line"] not in LINES and r["line"] not in JUDGMENT:
                known = ", ".join((*LINES, *JUDGMENT))
                raise ValueError(f"{path}: unknown line {r['line']}; known: {known}")
            if r["line"] in JUDGMENT and q != JUDGMENT[r["line"]]:
                raise ValueError(f"{path}: the {r['line']} shares must be the approved rule {JUDGMENT[r['line']]}")
            if sum(q) != 1 or any(x < 0 for x in q):
                raise ValueError(f"{path}: the {r['line']} shares must be non-negative and sum to exactly 1")
            if (r["cik"], r["line"]) in keys:
                raise ValueError(f"{path}: {r['line']} for CIK {r['cik']} is listed twice")
            keys.add((r["cik"], r["line"]))
            out.append(Share(int(r["cik"]), r["line"], q, r["years"], date.fromisoformat(r["cutoff"]),
                             r["approved_by"], r["approved_in"], r["evidence"]))  # fmt: skip
    return tuple(out)


def require_approved(rows: tuple[Share, ...], cik: int) -> dict[str, tuple[Decimal, ...]]:
    """The approved shares of each allocated line; refuses a missing line or one without its approval (H9, LL7). A
    historical line replaced by judgment rows (repurchases, D-076) is not used, approved or not."""
    mine = {r.line: r for r in rows if r.cik == cik and r.line in ALLOCATED}
    missing = [line for line in ALLOCATED if line not in mine]
    pending = [line for line in ALLOCATED if line in mine and not mine[line].approved]
    if missing or pending:
        raise ValueError(f"the seasonality table for CIK {cik} is not approved (H9, LL7): "
                         + "; ".join(x for x in (f"missing {', '.join(missing)}" if missing else "",
                                                  f"awaiting approval: {', '.join(pending)}" if pending else "")
                                     if x))  # fmt: skip
    return {line: mine[line].shares for line in ALLOCATED}
