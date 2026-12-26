"""Cited intangible amortization for the projection (M2 increment 2; decision J4, D-034).

Two sets of filed XBRL facts. Each comes from a filing the history already uses, so nothing later
than the model's date enters:
- the expense of each history year (`AmortizationOfIntangibleAssets`), from the filing that supplies
  that year's cash-flow statement. Standardized D&A is one total; subtracting this expense splits it
  into depreciation and amortization;
- the estimated expense for each of the next five years
  (`FiniteLivedIntangibleAssetsAmortizationExpense...`), from the opening balance sheet's 10-K, at
  the base date. It covers the finite-lived intangibles held at that date.

These are filed values with their accession numbers, so no curated rows are involved.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import duckdb

from aegis.model.history import MILLION, History

EXPENSE = "AmortizationOfIntangibleAssets"
ESTIMATE = (
    "FiniteLivedIntangibleAssetsAmortizationExpenseNextTwelveMonths",
    "FiniteLivedIntangibleAssetsAmortizationExpenseYearTwo",
    "FiniteLivedIntangibleAssetsAmortizationExpenseYearThree",
    "FiniteLivedIntangibleAssetsAmortizationExpenseYearFour",
    "FiniteLivedIntangibleAssetsAmortizationExpenseYearFive",
)
ANNUAL_DAYS = range(350, 381)  # the length of a fiscal-year duration fact, in days


@dataclass(frozen=True)
class Amortization:
    expense: dict[int, float]  # fiscal year -> $m, for history years with a filed value
    expense_source: dict[int, str]  # fiscal year -> the filing it comes from
    estimate: tuple[float, ...]  # $m for forecast years 1, 2, ... from the opening balance sheet's 10-K
    source: str  # that 10-K


def _values(con: duckdb.DuckDBPyConnection, cik: int, concept: str, accession: str, end: date, *,
            instant: bool) -> set[float]:  # fmt: skip
    rows = con.execute(
        "select distinct value, period_start from fact where cik = ? and taxonomy = 'us-gaap' and concept = ? "
        "and accession = ? and period_end = ? and unit = 'USD'",
        [cik, concept, accession, end],
    ).fetchall()
    if instant:
        return {float(v) / MILLION for v, start in rows if start is None}
    return {float(v) / MILLION for v, start in rows if start is not None and (end - start).days + 1 in ANNUAL_DAYS}


def _one(found: set[float], what: str) -> float | None:
    if len(found) > 1:
        raise ValueError(f"{what} has conflicting values {sorted(found)}")
    return found.pop() if found else None


def load(con: duckdb.DuckDBPyConnection, history: History) -> Amortization | None:
    """The cited amortization for `history`, or None if the opening 10-K tags no estimate."""
    base = history.base_year
    source = history.accession[("BS", base)]
    estimate = [
        _one(_values(con, history.cik, c, source, history.period_end[base], instant=True), f"{c} in {source}")
        for c in ESTIMATE
    ]
    if all(v is None for v in estimate):
        return None
    if any(v is None for v in estimate):
        missing = [c for c, v in zip(ESTIMATE, estimate, strict=True) if v is None]
        raise ValueError(f"the amortization estimate in {source} is incomplete: no {missing}")
    expense, expense_source = {}, {}
    for year in history.years:
        accession = history.accession.get(("CF", year))
        if accession is None:
            continue
        found = _values(con, history.cik, EXPENSE, accession, history.period_end[year], instant=False)
        value = _one(found, f"{EXPENSE} FY{year} in {accession}")
        if value is not None:
            expense[year], expense_source[year] = value, accession
    return Amortization(expense, expense_source, tuple(estimate), source)
