"""Synthetic inputs for the M2 model tests. All numbers are made up and describe no real company."""

from __future__ import annotations

from datetime import date

import pandas as pd

from aegis.model import assumptions as asm
from aegis.model.history import History, from_frame
from aegis.model.schedules import DebtSchedule, Tranche

CIK = 999
AS_OF = date(2025, 3, 3)
BASE = 2024
BASE_DATE = date(2024, 12, 31)

# FY2024 in $ millions. The balance sheet foots exactly: assets 950 = claims 950.
IS_2024 = {"revenue": 1000, "cogs": -600, "gross_profit": 400, "sga": -200, "operating_income": 200,
           "interest_net": -15, "pretax_income": 185, "income_tax": -37, "net_income": 148}  # fmt: skip
BS_2024 = {"cash": 100, "accounts_receivable": 80, "inventory": 60, "prepaid_other_current": 20,
           "total_current_assets": 260, "ppe_net": 500, "goodwill": 100, "intangibles": 50,
           "other_noncurrent_assets": 30, "deferred_tax_assets": 10, "total_assets": 950, "accounts_payable": 50,
           "accrued_liabilities": 40, "accrued_income_taxes": 10, "short_term_debt": 20, "current_ltd": 100,
           "total_current_liabilities": 220, "long_term_debt": 300, "other_lt_liabilities": 30,
           "deferred_tax_liabilities": 20, "total_liabilities": 570, "total_equity": 380,
           "total_liabilities_and_equity": 950}  # fmt: skip
CF_2024 = {"d_and_a": 50, "stock_comp": 10, "cfo": 220, "capex": -60, "cfi": -60, "dividends": -50, "buybacks": -20,
           "cff": -150, "net_change_cash": 10, "cash_cf_begin": 90, "cash_cf_end": 100}  # fmt: skip


def synthetic_history(bs_changes: dict[str, float] | None = None, as_of: date = AS_OF) -> History:
    rows = []
    for statement, lines in (("IS", IS_2024), ("BS", BS_2024 | (bs_changes or {})), ("CF", CF_2024)):
        for line, value in lines.items():
            start = None if statement == "BS" else date(BASE, 1, 1)
            rows.append([CIK, f"as_of:{as_of}", BASE, start, BASE_DATE, statement, line, value * 1_000_000, "fact",
                         None, "0000000999-25-000001", None, None])  # fmt: skip
    frame = pd.DataFrame(rows, columns=["cik", "basis", "fiscal_year", "period_start", "period_end", "statement",
                                        "line_item", "value", "source", "concept", "accession", "override_id",
                                        "fact_id"])  # fmt: skip
    return from_frame(frame, CIK, as_of)


def direct_history(bs_changes: dict[str, float] | None = None, scale: float = 1.0) -> History:
    """The same History built without pandas, for the many-example property tests; `scale` multiplies every
    amount."""
    values = {}
    for lines in (IS_2024, BS_2024 | (bs_changes or {}), CF_2024):
        values |= {(line, BASE): float(v) * scale for line, v in lines.items()}
    accession = {(s, BASE): "0000000999-25-000001" for s in ("IS", "BS", "CF")}
    return History(CIK, AS_OF, f"as_of:{AS_OF}", (BASE,), values, {BASE: BASE_DATE}, accession)


def schedule(
    capacity: float = 200.0,
    valve: float = 20.0,
    tranches: tuple[Tranche, ...] | None = None,
    expiry: date | None = None,
    cp: float = 0.0,
    bank: float = 0.0,
) -> DebtSchedule:
    """`valve` is the revolver drawn at the base date; the synthetic balance sheet's short-term debt is 20,
    so a test that changes the tiers changes it too (`short_term`)."""
    tranches = tranches or (
        Tranche("t1", 100.0, 0.05, date(2025, 7, 2)),  # matures mid-year: 183 of 365 days
        Tranche("t2", 300.0, 0.04, date(2030, 6, 30)),
    )
    return DebtSchedule(BASE_DATE, "0000000999-25-000001", tranches, cp, bank, valve, capacity, 0.0, expiry)


def short_term(total: float) -> dict[str, float]:
    """Balance-sheet changes for short-term debt of `total` instead of 20, still footing (equity absorbs it)."""
    extra = total - BS_2024["short_term_debt"]
    return {
        "short_term_debt": total,
        "total_current_liabilities": BS_2024["total_current_liabilities"] + extra,
        "total_liabilities": BS_2024["total_liabilities"] + extra,
        "total_equity": BS_2024["total_equity"] - extra,
    }


BASE_ITEMS = {
    "revenue_growth": 0.10, "gross_margin": 0.40, "sga_pct_revenue": 0.20, "restructuring": 0.0,
    "impairment_goodwill": 0.0, "impairment_intangibles": 0.0, "impairment_ppe": 0.0, "other_operating": -10.0,
    "other_nonoperating": -5.0, "tax_rate": 0.25, "loss_tax_benefit_rate": 0.0, "dso_days": 36.5, "dio_days": 73.0,
    "dpo_days": 36.5,
    "prepaid_pct_revenue": 0.02, "accrued_pct_revenue": 0.04, "capex_pct_revenue": 0.06, "depreciation_rate": 0.10,
    "amortization": 5.0, "stock_comp_pct_revenue": 0.01, "dividend_growth": 0.10, "buybacks_program": 30.0,
    "min_cash": 80.0, "valve_rate": 0.05, "cash_rate": 0.02, "refinance_share": 0.5, "refinance_coupon": 0.06,
    "refinance_tenor_years": 5.0, "revolver_refinance_share": 0.0, "cp_rollover_after_expiry": 0.0,
    "bank_rollover_share": 1.0, "cp_rate": 0.05, "bank_rate": 0.05,
    "buybacks_offset": 0.0, "buyback_new_authorization": 0.0,
}  # fmt: skip


def assumption_set(horizon: int = 1, as_of: date = AS_OF, **changes) -> asm.AssumptionSet:
    """A complete set; each value is one number for every year or a list with one value per year."""
    values = BASE_ITEMS | changes
    items = {k: {"values": v, "basis": "judgment:test"} for k, v in values.items()}
    return asm.build(cik=CIK, scenario="test", as_of=as_of, horizon_years=horizon, items=items)
