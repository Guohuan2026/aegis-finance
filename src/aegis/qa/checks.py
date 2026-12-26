"""Accounting QA on standardized statements: identities, footings and the cash roll-forward.

A check sums signed line items and compares the sum with a reported total from the same filing.
Tolerance comes from display rounding: each reported value may be off by half a display unit, so a
check over n values tolerates n x 0.5 x unit. The unit is inferred per statement from all of that
statement's values (the largest power of ten, up to a million, that divides every one of them): a
few round numbers in one check must not widen its tolerance. No residual is ever plugged.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import pandas as pd

QA_COLUMNS = (
    "cik", "basis", "fiscal_year", "check_name", "statement", "expected", "computed", "residual",
    "tolerance", "status", "detail",
)  # fmt: skip


@dataclass(frozen=True)
class Check:
    name: str
    statement: str
    terms: tuple[str, ...]
    total: str
    optional: tuple[str, ...] = ()  # terms a filer may legitimately not report; absent ones count as 0
    description: str = ""


CHECKS = (
    Check("bs_identity", "BS", ("total_liabilities", "total_equity"), "total_liabilities_and_equity",
          description="liabilities + equity = total liabilities and equity"),
    Check("bs_assets_equal_claims", "BS", ("total_assets",), "total_liabilities_and_equity",
          description="total assets = total liabilities and equity"),
    Check("bs_current_assets_footing", "BS",
          ("cash", "accounts_receivable", "inventory", "prepaid_other_current"), "total_current_assets",
          optional=("prepaid_other_current",)),
    Check("bs_total_assets_footing", "BS",
          ("total_current_assets", "ppe_net", "goodwill", "intangibles", "deferred_tax_assets",
           "other_noncurrent_assets"), "total_assets",
          optional=("goodwill", "intangibles", "deferred_tax_assets", "other_noncurrent_assets")),
    Check("bs_current_liabilities_footing", "BS",
          ("accounts_payable", "accrued_liabilities", "accrued_income_taxes", "short_term_debt", "current_ltd"),
          "total_current_liabilities",
          optional=("accrued_liabilities", "accrued_income_taxes", "short_term_debt", "current_ltd")),
    Check("bs_total_liabilities_footing", "BS",
          ("total_current_liabilities", "long_term_debt", "other_lt_liabilities", "deferred_tax_liabilities"),
          "total_liabilities", optional=("other_lt_liabilities", "deferred_tax_liabilities")),
    Check("is_gross_profit", "IS", ("revenue", "cogs"), "gross_profit"),
    Check("is_operating_income", "IS", ("gross_profit", "sga", "restructuring_costs", "impairment_charges"),
          "operating_income", optional=("restructuring_costs", "impairment_charges"),
          description="gross profit foots to operating income through the printed operating lines"),
    Check("is_pretax_income", "IS", ("operating_income", "interest_net", "other_nonoperating"), "pretax_income",
          optional=("other_nonoperating",)),
    Check("is_net_income", "IS", ("pretax_income", "income_tax", "nci_income"), "net_income",
          optional=("nci_income",)),
    Check("cf_statement_internal", "CF", ("cfo", "cfi", "cff", "fx_effect", "held_for_sale_cash_change"),
          "net_change_cash", optional=("fx_effect", "held_for_sale_cash_change"),
          description="the cash flow statement adds up to its own net change in cash"),
    Check("cf_balance_link", "CF", ("cash_cf_begin", "net_change_cash"), "cash_cf_end",
          description="opening cash + net change = closing cash"),
)  # fmt: skip


def display_unit(values: list[Decimal]) -> Decimal:
    for unit in (10**6, 10**5, 10**4, 10**3, 10**2, 10, 1):
        if all(v % unit == 0 for v in values):
            return Decimal(unit)
    return Decimal(1)


def run_checks(std: pd.DataFrame, checks: tuple[Check, ...] = CHECKS) -> pd.DataFrame:
    rows = []
    for (cik, basis, fiscal_year), group in std.groupby(["cik", "basis", "fiscal_year"], sort=True):
        values = dict(zip(group["line_item"], group["value"], strict=True))
        units = {stmt: display_unit(list(rows["value"])) for stmt, rows in group.groupby("statement")}
        for check in checks:
            if check.statement not in units:
                continue  # no statement of this kind for the year under this basis
            names = (*check.terms, check.total)
            missing = [n for n in names if n not in values and n not in check.optional]
            if missing:
                rows.append([cik, basis, fiscal_year, check.name, check.statement, None, None, None, None,
                             "missing_input", "missing: " + ", ".join(missing)])  # fmt: skip
                continue
            used = [values[n] for n in check.terms if n in values]
            computed = sum(used, Decimal(0))
            expected = values[check.total]
            tolerance = Decimal("0.5") * units[check.statement] * (len(used) + 1)
            residual = computed - expected
            absent = [n for n in check.optional if n not in values]
            detail = "not reported, counted as 0: " + ", ".join(absent) if absent else ""
            status = "pass" if abs(residual) <= tolerance else "fail"
            rows.append([cik, basis, fiscal_year, check.name, check.statement, expected, computed, residual,
                         tolerance, status, detail])  # fmt: skip
    return pd.DataFrame(rows, columns=QA_COLUMNS)


def coverage(std: pd.DataFrame, required: list[str]) -> pd.DataFrame:
    """Required line items missing per fiscal year (an empty `missing` list means full coverage)."""
    out = []
    for (cik, basis, fiscal_year), group in std.groupby(["cik", "basis", "fiscal_year"], sort=True):
        present = set(group["line_item"])
        out.append([cik, basis, fiscal_year, sorted(set(required) - present)])
    return pd.DataFrame(out, columns=["cik", "basis", "fiscal_year", "missing"])
