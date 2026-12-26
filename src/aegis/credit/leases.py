"""Operating lease inputs for the lease-adjusted credit metrics (M3 increment 2, slice 2b; Codex HH, D-069).

Finance leases are already inside reported debt, D&A and net interest: the 10-K's lease note classifies their
liabilities in the current portion of long-term debt and in long-term debt (Hershey FY2025 10-K page 74), and the
debt note lists them as a line of total long-term debt (page 68). So only operating leases are added (HH1).

The inputs are named in a cited map, `data/curated/lease_inputs.csv`. Each year's values come from the filing the
model's history uses for that year (HH5, amended): balances from the balance sheet's filing, where the liability
parts must reconcile within that one filing; the operating lease cost from the income statement's filing or, where
that filing does not report it, from the latest annual filing available at the cutoff that does (named in `notes`).

Checks for each year, all within the balance sheet's filing, with the rounding tolerance of the filing tie-outs:

- `operating_total`: current + non-current operating lease liabilities equal the tagged total, where it is tagged;
- `finance_parts`: current + non-current finance lease liabilities equal the debt note's finance lease line;
- `debt_note`: the debt note's total long-term debt equals the statements' current portion plus long-term debt;
- `finance_within`: the finance lease total is no larger than the current portion plus long-term debt. The bound is on
  the total, not line by line (Codex HH8): the current portion is a net carrying amount, and Hershey's FY2021 current
  portion (2.844 $m, no notes due within a year) is below its finance lease current part (3.564 $m), consistent with
  an allocation of the debt carrying adjustments whose split the filing does not show.

The operating lease liability is used only when both parts are reported, `operating_total` does not fail and the
three finance checks pass; otherwise it is None and the ratios that need it are "not available", never a zero lease.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb

from aegis.credit import quarterly
from aegis.model import history as hist
from aegis.qa.checks import display_unit

INPUTS = Path("data/curated/lease_inputs.csv")
FIELDS = ("input", "priority", "concept", "caption", "source")
NAMES = ("op_lease_current", "op_lease_noncurrent", "op_lease_total", "op_lease_cost", "fin_lease_current",
         "fin_lease_noncurrent", "fin_lease_total", "debt_note_total")  # fmt: skip
DURATIONS = ("op_lease_cost",)
FINANCE_CHECKS = ("finance_parts", "debt_note", "finance_within")
ANNUAL_FORMS = ("10-K", "10-K/A")
MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class LeaseInput:
    input: str
    priority: int
    concept: str
    caption: str
    source: str


def read_inputs(path: str | Path = INPUTS) -> dict[str, tuple[LeaseInput, ...]]:
    """The cited map: each input's concepts in priority order; every input named, each priority once."""
    found: dict[str, list[LeaseInput]] = {}
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(FIELDS)}")
        for r in reader:
            if r["input"] not in NAMES:
                raise ValueError(f"{path}: unknown input {r['input']}; known: {', '.join(NAMES)}")
            if not (r["concept"] and r["caption"] and r["source"]):
                raise ValueError(f"{path}: {r['input']} needs a concept, a caption and a source")
            d = LeaseInput(r["input"], int(r["priority"]), r["concept"], r["caption"], r["source"])
            if any(x.priority == d.priority for x in found.get(d.input, ())):
                raise ValueError(f"{path}: {d.input} is listed twice at priority {d.priority}")
            found.setdefault(d.input, []).append(d)
    missing = [n for n in NAMES if n not in found]
    if missing:
        raise ValueError(f"{path}: no concept for {', '.join(missing)}")
    return {n: tuple(sorted(found[n], key=lambda d: d.priority)) for n in NAMES}


@dataclass(frozen=True)
class Check:
    name: str
    status: str  # "pass" | "fail" | "not tagged"
    detail: str


@dataclass(frozen=True)
class LeaseYear:
    fiscal_year: int
    balance_filing: str
    cost_filing: str | None
    op_lease_liability: float | None  # $ millions; None unless reported, reconciled and finance leases verified
    op_lease_cost: float | None  # $ millions
    checks: tuple[Check, ...]
    notes: tuple[str, ...]

    @property
    def finance_in_debt(self) -> bool:
        return all(c.status == "pass" for c in self.checks if c.name in FINANCE_CHECKS)


class _Facts:
    """One company's facts for the mapped concepts: balances by date, annual durations by end date."""

    def __init__(self, con: duckdb.DuckDBPyConnection, cik: int, concepts: set[str]):
        marks = ", ".join("?" * len(concepts))
        rows = con.execute(
            f"""SELECT accession, concept, period_start, period_end, value FROM fact
                WHERE cik = ? AND taxonomy = 'us-gaap' AND unit = 'USD' AND concept IN ({marks})""",
            [cik, *sorted(concepts)],
        ).fetchall()
        self.values: dict[tuple[str, str, str | None, date], set[Decimal]] = {}  # kind: None (balance), annual
        for accession, concept, start, end, value in rows:
            if start is not None and not quarterly.ANNUAL_DAYS[0] <= (end - start).days <= quarterly.ANNUAL_DAYS[1]:
                continue
            key = (accession, concept, None if start is None else "annual", end)
            self.values.setdefault(key, set()).add(value)

    def get(self, accession: str, defs: tuple[LeaseInput, ...], end: date, duration: bool) -> Decimal | None:
        for d in defs:
            found = self.values.get((accession, d.concept, "annual" if duration else None, end))
            if found:
                if len(found) > 1:
                    raise ValueError(f"{accession} reports {d.concept} at {end} with different values: {sorted(found)}")
                return next(iter(found))
        return None


def _tie(name: str, parts: list[Decimal | None], total: Decimal | None, what: str) -> Check:
    if any(p is None for p in parts) or total is None:
        return Check(name, "not tagged", f"{what}: not all reported in the filing")
    residual = sum(parts, Decimal(0)) - total
    tolerance = Decimal("0.5") * display_unit([abs(v) for v in [*parts, total]]) * (len(parts) + 1)
    status = "pass" if abs(residual) <= tolerance else "fail"
    return Check(name, status, f"{what}: residual {residual / MILLION:.3f} $m (tolerance {tolerance / MILLION:.3f})")


def _usd(h: hist.History, line: str, year: int) -> Decimal:
    return Decimal(round(h.value(line, year, 0.0) * 1_000_000))


def lease_years(con: duckdb.DuckDBPyConnection, h: hist.History,
                inputs: str | Path = INPUTS) -> tuple[LeaseYear, ...]:  # fmt: skip
    """The lease inputs and checks for every year of the history, point in time at the history's cutoff."""
    defs = read_inputs(inputs)
    facts = _Facts(con, h.cik, {d.concept for ds in defs.values() for d in ds})
    annual = sorted((f for f in quarterly.eligible_filings(con, h.cik, h.as_of).values() if f.form in ANNUAL_FORMS),
                    key=lambda f: f.available_at, reverse=True)  # fmt: skip
    out = []
    for y in h.years:
        end, bs = h.period_end[y], h.accession[("BS", y)]
        v = {n: facts.get(bs, defs[n], end, duration=False) for n in NAMES if n not in DURATIONS}
        checks = (
            _tie("operating_total", [v["op_lease_current"], v["op_lease_noncurrent"]], v["op_lease_total"],
                 "operating lease liabilities, current + non-current = total"),
            _tie("finance_parts", [v["fin_lease_current"], v["fin_lease_noncurrent"]], v["fin_lease_total"],
                 "finance lease liabilities, current + non-current = the debt note's line"),
            _tie("debt_note", [_usd(h, "current_ltd", y), _usd(h, "long_term_debt", y)], v["debt_note_total"],
                 "statements' current portion + long-term debt = the debt note's total long-term debt"),
            _within(v["fin_lease_total"], _usd(h, "current_ltd", y) + _usd(h, "long_term_debt", y)),
        )  # fmt: skip
        notes = []
        parts = (v["op_lease_current"], v["op_lease_noncurrent"])
        liability = None
        if None in parts:
            notes.append(f"FY{y}: operating lease liabilities not reported in {bs}")
        elif checks[0].status == "fail":
            notes.append(f"FY{y}: operating lease liabilities do not reconcile in {bs}")
        elif not all(c.status == "pass" for c in checks[1:]):
            notes.append(f"FY{y}: finance leases not shown to be inside reported debt in {bs}")
        else:
            liability = float(sum(parts, Decimal(0)) / MILLION)
        cost, cost_filing = _cost(facts, defs["op_lease_cost"], end, h.accession[("IS", y)], annual)
        if cost is None:
            notes.append(f"FY{y}: operating lease cost not reported in any annual filing available at {h.as_of}")
        elif cost_filing != h.accession[("IS", y)]:
            notes.append(f"FY{y}: operating lease cost from {cost_filing} (the income statement's filing "
                         f"{h.accession[('IS', y)]} does not report it)")  # fmt: skip
        out.append(LeaseYear(y, bs, cost_filing, liability, None if cost is None else float(cost / MILLION),
                             checks, tuple(notes)))  # fmt: skip
    return tuple(out)


def _within(fin_total: Decimal | None, debt_lines: Decimal) -> Check:
    what = "finance lease total no larger than the current portion + long-term debt"
    if fin_total is None:
        return Check("finance_within", "not tagged", f"{what}: not reported in the filing")
    return Check("finance_within", "pass" if fin_total <= debt_lines else "fail",
                 f"{what}: {fin_total / MILLION:.3f} vs {debt_lines / MILLION:.3f} $m")  # fmt: skip


def _cost(facts: _Facts, defs: tuple[LeaseInput, ...], end: date, income_filing: str,
          annual: list[quarterly.Filing]) -> tuple[Decimal | None, str | None]:  # fmt: skip
    for accession in [income_filing, *(f.accession for f in annual if f.accession != income_filing)]:
        value = facts.get(accession, defs, end, duration=True)
        if value is not None:
            return value, accession
    return None, None
