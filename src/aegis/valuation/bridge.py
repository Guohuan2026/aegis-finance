"""The bridge from enterprise value to value per share (M3 increment 6, slice 6d; D-096).

At the DCF's valuation date, the latest verified balance sheet (2026-09-27 for Hershey), from the facts of the 10-Q
the quarterly schedule opened from:

- plus cash (the concept map's `cash` line, which for Hershey includes restricted cash);
- less borrowings at carrying value: the `short_term_debt`, `current_ltd` and `long_term_debt` lines, finance leases
  included; operating leases are not subtracted because their rent is inside EBIT, and supplier finance stays in
  payables (operating);
- less the net unfunded pension and other post-retirement liability (non-current liabilities less the overfunded
  plans' asset) after tax at the marginal rate (§21.3);
- less noncontrolling interests where the filing reports them;
- plus the present value of `other_nonoperating` after tax. FCFF leaves the line out (§21.1), but the effective tax
  rate it uses keeps the tax credits whose cost the line carries, so the cost is valued here on the DCF's own timing:
  each year after the stub at mid-year and a terminal value growing at g (the stub's cash from operations
  already carries the quarter's share).

Equity is divided by the diluted shares at the same date: common outstanding (issued less treasury), Class B, which
converts into common one for one at any time, and the dilutive securities of the quarter's EPS note, from the cited
table `data/curated/valuation_shares.csv`. Both classes get the same value per share. The value at the valuation
date is rolled forward to the cutoff at the cost of equity and labelled so; dividends in between are ignored.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb

from aegis.standardize import statements as st
from aegis.valuation import dcf
from aegis.valuation import fcff as vf

SHARES = Path("data/curated/valuation_shares.csv")
FIELDS = ("cik", "as_of", "accession", "share_class", "kind", "shares", "citation", "author", "approved_by")
KEYS = (("common", "issued"), ("common", "treasury"), ("class_b", "issued"), ("common", "dilutive"))
DEBT = ("short_term_debt", "current_ltd", "long_term_debt")
PENSION = (
    ("DefinedBenefitPensionPlanLiabilitiesNoncurrent", 1),
    ("OtherPostretirementDefinedBenefitPlanLiabilitiesNoncurrent", 1),
    ("DefinedBenefitPlanAssetsForPlanBenefitsNoncurrent", -1),
)
NCI = ("MinorityInterest",)
MILLION = 1e6


@dataclass(frozen=True)
class Balances:
    as_of: date
    accession: str
    cash: float
    debt: dict[str, float]  # line -> $m
    pension: float  # net unfunded, pre-tax $m
    nci: float  # $m, 0 when not reported


@dataclass(frozen=True)
class Shares:
    as_of: date
    accession: str
    common_outstanding: int
    class_b: int
    dilutive: int

    @property
    def diluted(self) -> int:
        return self.common_outstanding + self.class_b + self.dilutive


@dataclass(frozen=True)
class Bridge:
    enterprise_value: float
    cash: float
    debt: float
    pension_after_tax: float
    nci: float
    other_nonoperating: float  # present value after tax, signed (a cost is negative)
    equity: float
    shares: int
    per_share: float  # at the valuation date
    cutoff: date
    per_share_at_cutoff: float  # rolled forward at the cost of equity


def _instant(con: duckdb.DuckDBPyConnection, accession: str, concept: str, as_of: date) -> float | None:
    row = con.execute(
        """SELECT value FROM fact WHERE accession = ? AND taxonomy = 'us-gaap' AND concept = ? AND unit = 'USD'
           AND period_start IS NULL AND period_end = ?""",
        [accession, concept, as_of],
    ).fetchone()
    return None if row is None else float(row[0]) / MILLION


def balances(con: duckdb.DuckDBPyConnection, accession: str, as_of: date) -> Balances:
    """The balance-sheet claims at `as_of` from the filing `accession`; refuses a line the filing does not report."""
    cmap = st.load_concept_map()

    def line(name: str) -> float:
        for concept, sign in cmap[name]:
            v = _instant(con, accession, concept, as_of)
            if v is not None:
                return sign * v
        raise ValueError(f"{name} is not reported in {accession} at {as_of}")

    pension = 0.0
    for concept, sign in PENSION:
        v = _instant(con, accession, concept, as_of)
        if v is None:
            raise ValueError(f"{concept} is not reported in {accession} at {as_of}")
        pension += sign * v
    nci = sum(v for c in NCI if (v := _instant(con, accession, c, as_of)) is not None)
    return Balances(as_of, accession, line("cash"), {n: line(n) for n in DEBT}, pension, nci)


def read_shares(cik: int, as_of: date, accession: str, path: str | Path = SHARES) -> Shares:
    """The four cited counts at `as_of` from `accession`: each with a citation and an approver, whole numbers, once."""
    path = Path(path)
    found: dict[tuple[str, str], int] = {}
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(FIELDS)}")
        for r in reader:
            if None in r or None in r.values():
                raise ValueError(f"{path}: a row has the wrong number of fields")
            key = (r["share_class"], r["kind"])
            if key not in KEYS:
                raise ValueError(f"{path}: unknown share class and kind {key}")
            if not r["shares"].isdigit():
                raise ValueError(f"{path}: {key} shares must be a whole, non-negative number")
            if not r["citation"].strip() or not r["approved_by"].strip():
                raise ValueError(f"{path}: {key} needs its citation and who approved it")
            if (int(r["cik"]), date.fromisoformat(r["as_of"]), r["accession"]) != (cik, as_of, accession):
                continue
            if key in found:
                raise ValueError(f"{path}: two {key} rows at {as_of}")
            found[key] = int(r["shares"])
    missing = [f"{c} {k}" for c, k in KEYS if (c, k) not in found]
    if missing:
        raise ValueError(f"{path}: no {', '.join(missing)} for CIK {cik} at {as_of} from {accession}")
    outstanding = found[("common", "issued")] - found[("common", "treasury")]
    if outstanding <= 0:
        raise ValueError(f"{path}: common outstanding at {as_of} is not positive")
    return Shares(as_of, accession, outstanding, found[("class_b", "issued")], found[("common", "dilutive")])


def nonoperating_value(d: dcf.Dcf, stub_end: date, years: tuple[vf.Year, ...], other: dict[int, float]) -> float:
    """Present value of `other_nonoperating` after each year's tax rate for the years after the stub, at mid-year, and
    a terminal value growing at g, on the DCF's timing. The stub needs none: its cash from operations (§21.4) already
    carries the quarter's share of the line."""
    if not years:
        raise ValueError("no forecast years after the stub")
    stub = (stub_end - d.valuation_date).days / dcf.DAYS
    factor = lambda t: (1 + d.wacc) ** -t  # noqa: E731
    pv = sum(other[y.fiscal_year] * (1 - y.tax_rate) * factor(stub + k - 0.5) for k, y in enumerate(years, start=1))
    last = years[-1]
    terminal = other[last.fiscal_year] * (1 - last.tax_rate) * (1 + d.growth) / (d.wacc - d.growth)
    return pv + terminal * factor(stub + len(years))


def bridge(d: dcf.Dcf, b: Balances, s: Shares, other_value: float, marginal_tax: float, cost_of_equity: float,
           cutoff: date) -> Bridge:  # fmt: skip
    """Equity and value per share from the DCF; refuses dates that do not line up or a non-positive equity."""
    if b.as_of != d.valuation_date or s.as_of != d.valuation_date:
        raise ValueError(f"the balance sheet ({b.as_of}) and shares ({s.as_of}) must be at {d.valuation_date}")
    if b.accession != s.accession:
        raise ValueError(f"the balances ({b.accession}) and shares ({s.accession}) come from different filings")
    if cutoff < d.valuation_date:
        raise ValueError(f"the cutoff {cutoff} is before the valuation date {d.valuation_date}")
    debt = sum(b.debt.values())
    pension = b.pension * (1 - marginal_tax)
    equity = d.enterprise_value + b.cash - debt - pension - b.nci + other_value
    if not (math.isfinite(equity) and equity > 0):
        raise ValueError(f"equity {equity:,.1f} $m is not positive: no value per share")
    per_share = equity * MILLION / s.diluted
    rolled = per_share * (1 + cost_of_equity) ** ((cutoff - d.valuation_date).days / dcf.DAYS)
    return Bridge(d.enterprise_value, b.cash, debt, pension, b.nci, other_value, equity, s.diluted, per_share, cutoff,
                  rolled)  # fmt: skip
