"""Rolling four-quarter covenant coverage at each forecast quarter end (M3 increment 3, slice 3c; CC5, D-079).

Section 5.03 (§17.2) at every quarter end of the quarterly liquidity schedule (§18.2): Pre-Tax Income from
Continuing Operations (PTI) against Consolidated Interest Expense (CIE), both over the four quarters then ended,
of not less than 2.0. Every result is a modelled estimate, never a compliance conclusion.

- **Blocks.** The first fiscal year's actual quarters come from its 10-Qs (each year-to-date column less the one
  before), with Guohuan's approved adjustments whose period lies inside the column; then the stub; then the modelled
  quarters. The stub must be a single quarter (a third-quarter snapshot), so every window is whole blocks.
- **PTI, modelled.** The run's pre-tax income plus its net interest (PTI adds net interest back, so it does not
  depend on the schedule's interest). The stub is the run's first-year PTI less the actual year to date, as for the
  cash flows (LL4); later years are split evenly over their quarters (Claude's rule, D-079; no seasonality row is
  approved for income).
- **CIE, modelled.** The schedule's quarterly interest (notes and short-term, less cash income) plus capitalized
  interest held at its last actual four quarters, a quarter each.
- **Output.** Each window's PTI, CIE, ratio, headroom (PTI - 2.0 x CIE) and the share PTI could fall before a breach,
  beside the actual four quarters to the snapshot from the covenant calculator (§17.4), labelled
  "modelled estimate, not a compliance conclusion".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import duckdb

from aegis.credit import covenants, quarterly
from aegis.treasury import liquidity

THRESHOLD = float(covenants.THRESHOLD)
LABEL = "modelled estimate, not a compliance conclusion; quarterly allocation of run {run}"
EVEN = (0.25, 0.25, 0.25, 0.25)  # D-079: modelled PTI within a forecast year


@dataclass(frozen=True)
class Block:
    label: str
    end: date
    kind: str  # "actual" | "stub" | "modelled"
    pti: float  # $m
    cie: float  # $m
    weight: int  # quarters it covers


@dataclass(frozen=True)
class Window:
    end: date
    blocks: tuple[str, ...]
    pti: float
    cie: float

    @property
    def ratio(self) -> float | None:
        return self.pti / self.cie if self.cie > 0 else None

    @property
    def outcome(self) -> str:
        return "indeterminate" if self.cie <= 0 else "pass" if self.pti >= THRESHOLD * self.cie else "fail"

    @property
    def headroom(self) -> float | None:
        return None if self.cie <= 0 else self.pti - THRESHOLD * self.cie

    @property
    def decline(self) -> float | None:
        """The share PTI could fall before a breach, when it passes with positive PTI (as §17.2)."""
        return self.headroom / self.pti if self.outcome == "pass" and self.pti > 0 else None


@dataclass(frozen=True)
class Coverage:
    run_id: str
    cutoff: date
    actual: covenants.CovenantResult  # the four quarters to the snapshot
    capitalized_per_quarter: float
    blocks: tuple[Block, ...]
    windows: tuple[Window, ...]
    scenario_note: str = ""  # the run's set and validation unless it is the verified base (D-082)

    @property
    def label(self) -> str:
        return LABEL.format(run=self.run_id) + self.scenario_note

    @property
    def tightest(self) -> Window:
        determinate = [w for w in self.windows if w.ratio is not None] or list(self.windows)
        return min(determinate, key=lambda w: (w.ratio if w.ratio is not None else float("inf"), w.end))


def _m(x: Decimal) -> float:
    return float(x / liquidity.MILLION)


def ytd_quarter_ends(con, cik: int, cutoff: date, start: date, snapshot: date) -> list[date]:
    """The first fiscal year's 10-Q year-to-date column ends to the snapshot, from filings available at the cutoff."""
    eligible = [a for a, f in quarterly.eligible_filings(con, cik, cutoff).items() if f.form.startswith("10-Q")]
    anchor = [d.concept for d in quarterly.load_inputs()[quarterly.ANCHOR]]
    if not eligible:
        return []
    rows = con.execute(
        f"""SELECT DISTINCT period_end FROM fact WHERE cik = ? AND period_start = ? AND period_end <= ?
            AND concept IN ({", ".join("?" * len(anchor))}) AND accession IN ({", ".join("?" * len(eligible))})""",
        [cik, start, snapshot, *anchor, *eligible],
    ).fetchall()
    return sorted(r[0] for r in rows)


def actual_ytd(con, cik: int, cutoff: date, end: date, adjustments) -> tuple[date, float, float]:
    """(column start, PTI, CIE) of the year to date ending `end`, $m, with approved adjustments inside it; refused
    unless every period it reads is an approved quarter (DD5)."""
    fq = quarterly.four_quarters(con, cik, end, cutoff).require_clean()
    quarterly.require_approved(cik, fq.period_ends, fq.fiscal_year_ends)
    (col,) = [c for c in fq.columns if c.label == "ytd"]
    v = col.values
    eligible = set(quarterly.eligible_filings(con, cik, cutoff))
    counted = [a for a in adjustments if a.cik == cik and a.approved and a.accession in eligible
               and col.start <= a.period_start and a.period_end <= end]  # fmt: skip
    cnie = v["gross_interest_expense"] - v["capitalized_interest"] - v["interest_income"]
    pti = v["net_income"] + v.get("nci_income", Decimal(0)) + cnie + v["income_tax"]
    pti += sum((a.effect_usd for a in counted), Decimal(0))
    return col.start, _m(pti), _m(cnie + v["capitalized_interest"])


def coverage(con: duckdb.DuckDBPyConnection, cik: int, s: liquidity.Schedule,
             adjustments_path=covenants.ADJUSTMENTS) -> Coverage:  # fmt: skip
    b, years = s.run, s.run.years()
    if s.quarters[0].label != f"Q4 FY{years[0]} (stub)":
        raise ValueError(f"the stub from {s.as_of} spans more than one quarter, so four-quarter windows would split it")
    adjustments = covenants.read_adjustments(adjustments_path)
    actual = covenants.covenant_test(con, cik, s.as_of, s.cutoff, adjustments_path=adjustments_path)
    first = s.quarters[0]
    fy_start = date(years[0] - 1, 12, 31) + timedelta(days=1)
    ends = ytd_quarter_ends(con, cik, s.cutoff, fy_start, s.as_of)
    if not ends or ends[-1] != s.as_of or len(ends) != 3:
        raise ValueError(f"FY{years[0]}'s three quarters to {s.as_of} are not all reported at {s.cutoff}: {ends}")
    blocks, prev = [], (0.0, 0.0)
    for i, end in enumerate(ends):
        _, pti, cie = actual_ytd(con, cik, s.cutoff, end, adjustments)
        blocks.append(Block(f"Q{i + 1} FY{years[0]} (actual)", end, "actual", pti - prev[0], cie - prev[1], 1))
        prev = (pti, cie)
    capitalized = float(actual.lines["capitalized_interest"] / liquidity.MILLION) / 4
    run_pti = {y: b.forecast[("IS", "pretax_income", y)] - b.forecast[("IS", "interest_net", y)] for y in years}
    blocks.append(Block(first.label, first.end, "stub", run_pti[years[0]] - prev[0], first.interest + capitalized, 1))
    for q in s.quarters[1:]:
        share = EVEN[int(q.label[1]) - 1]
        blocks.append(Block(q.label, q.end, "modelled", run_pti[q.fiscal_year] * share, q.interest + capitalized, 1))
    windows = []
    for i in range(3, len(blocks)):
        group = blocks[i - 3 : i + 1]
        windows.append(Window(group[-1].end, tuple(x.label for x in group), sum(x.pti for x in group),
                              sum(x.cie for x in group)))  # fmt: skip
    return Coverage(s.run_id, s.cutoff, actual, capitalized, tuple(blocks), tuple(windows), b.scenario_note)
