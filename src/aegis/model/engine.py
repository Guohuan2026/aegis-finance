"""Annual three-statement projection (M2, first increment).

Conventions (ARCHITECTURE §5, D-006, decision J; METHODOLOGY §16):
- $ millions as floats, one column per fiscal year after the history's base year.
- No balancing plug: cash comes from the cash-flow statement, and the balance-sheet identity is checked,
  never forced.
- Interest is charged on opening balances plus time-weighted scheduled movements: a note accrues to its
  maturity date, and a re-issued note from that date. The valve (short-term debt and revolver) moves only
  at each year end, so interest never depends on the same year's cash: no circularity. The D-006
  benchmark (`interest_basis="average"`) charges valve and cash interest on average balances instead,
  solved as a fixed point; `aegis.model.benchmark` compares the two on conclusions.
- Short-term debt has three tiers (J5, D-042), each with its own rate: revolver draws, commercial paper
  and bank borrowings. At each year end, cash below the minimum draws the revolver, the only
  discretionary source, up to the committed capacity left after the commercial paper it backstops. A
  shortfall beyond that stays in cash and is reported, never filled: `min_cash_shortfall` (cash below
  the minimum) and `funding_gap` (cash below zero: a pro forma funding need). Cash above the minimum
  repays revolver draws only, then stays as cash; commercial paper and bank borrowings are repaid only
  when due. Bank lines are never committed capacity or liquidity (L54).
- The capacity is zero at any year end on or after the revolver's maturity: renewal is not assumed
  (D-033). On the maturity date (J9, D-042) the draws are repaid, except a share assumed refinanced as a
  new note, and commercial paper is repaid, except a share assumed rolled over without its backstop.
  Interest runs to that date. Bank borrowings have no disclosed term: each year end, the share
  `bank_rollover_share` of the opening balance rolls over and the rest is repaid.
- `principal_due_gross` is the principal maturing in the year; `refinanced_or_rolled` the part re-issued,
  refinanced or rolled over; `debt_due` the rest. `debt_service_shortfall` is the modelled annual
  debt-service shortfall before distributions: the part of `debt_due` that opening cash, operating and
  investing cash flow and the capacity still drawable at the year end cannot cover (J9).
- Annual model: balances at year ends only, so it cannot establish funding sufficiency within a year
  (J9, L53).
- Margins are total margins, as Hershey reports them: depreciation, amortization and stock-based
  compensation sit inside cost of goods sold and SG&A. They are added back in operating cash flow.
- Tax is the effective rate on pre-tax income. A loss year gets no benefit unless the set states a
  `loss_tax_benefit_rate`, received in cash the same year (J7, D-039).
- Restructuring and other operating items are cash in the same year. Each impairment names its asset
  line (goodwill, intangibles or PP&E): it reduces that balance and is added back in operating cash
  flow (J7, D-040). A set that would drive goodwill, intangibles or net PP&E below zero is refused,
  never capped (J4, D-039).
"""

from __future__ import annotations

import hashlib
import math
from calendar import isleap
from dataclasses import dataclass
from datetime import date

import pandas as pd

from aegis.model import authorization as auth_bridge
from aegis.model.assumptions import AssumptionSet
from aegis.model.history import History
from aegis.model.schedules import DebtSchedule, Tranche

ENGINE_VERSION = "m2.6"
INTEREST_BASES = ("opening", "average")  # the model's convention, and the D-006 benchmark
FIXED_POINT_TOL = 1e-12  # $m: the average-balance interest is settled when a pass moves it less than this
FIXED_POINT_PASSES = 100
ROUNDING_ULPS = 4  # O9 B (D-056): after its passes, a solve that flips within rounding of its own amounts is settled
ABS_TOL, REL_TOL = 1e-6, 1e-12  # VALIDATION §3: $1 and 1e-12, before the M2 measurement
DAYS = 365.0

IS_LINES = ("revenue", "cogs", "gross_profit", "sga", "restructuring", "impairment", "other_operating",
            "operating_income", "interest_expense_notes", "interest_expense_short_term", "interest_income_cash",
            "interest_net", "other_nonoperating", "pretax_income", "income_tax", "net_income")  # fmt: skip
ASSETS = ("cash", "accounts_receivable", "inventory", "prepaid_other_current", "ppe_net", "goodwill", "intangibles",
          "other_noncurrent_assets", "deferred_tax_assets")  # fmt: skip
CLAIMS = ("accounts_payable", "accrued_liabilities", "accrued_income_taxes", "short_term_debt", "current_ltd",
          "long_term_debt", "other_lt_liabilities", "deferred_tax_liabilities", "total_equity")  # fmt: skip
CURRENT_ASSETS = ("cash", "accounts_receivable", "inventory", "prepaid_other_current")
CURRENT_LIABILITIES = ("accounts_payable", "accrued_liabilities", "accrued_income_taxes", "short_term_debt",
                       "current_ltd")  # fmt: skip
NONCURRENT_LIABILITIES = ("long_term_debt", "other_lt_liabilities", "deferred_tax_liabilities")
BS_LINES = ("cash", "accounts_receivable", "inventory", "prepaid_other_current", "total_current_assets", "ppe_net",
            "goodwill", "intangibles", "other_noncurrent_assets", "deferred_tax_assets", "total_assets",
            "accounts_payable", "accrued_liabilities", "accrued_income_taxes", "short_term_debt", "current_ltd",
            "total_current_liabilities", "long_term_debt", "other_lt_liabilities", "deferred_tax_liabilities",
            "total_liabilities", "total_equity", "total_liabilities_and_equity")  # fmt: skip
CF_LINES = ("net_income", "depreciation", "amortization", "impairment_goodwill", "impairment_intangibles",
            "impairment_ppe", "stock_comp", "change_receivables", "change_inventory", "change_prepaid",
            "change_payables", "change_accrued", "cfo", "capex", "cfi", "ltd_issued", "ltd_repaid", "short_term_net",
            "dividends", "buybacks", "cff", "net_change_cash", "cash_begin", "cash_end")  # fmt: skip
IMPAIRED = {"goodwill": "impairment_goodwill", "intangibles": "impairment_intangibles", "ppe_net": "impairment_ppe"}
VALVE_LINES = ("revolver_opening", "cp_opening", "bank_opening", "due_at_expiry", "bank_due", "capacity", "available",
               "cash_before_valve", "min_cash", "draw", "repay_revolver", "revolver_closing", "cp_closing",
               "bank_closing", "undrawn_committed", "liquidity", "principal_due_gross", "refinanced_or_rolled",
               "debt_due", "debt_service_shortfall", "min_cash_shortfall", "funding_gap")  # fmt: skip
TIER_IDS = {"revolver": "revolver", "cp": "commercial_paper", "bank": "bank_borrowings"}  # rows of ModelResult.debt
OPTIONAL_BS = ("prepaid_other_current", "goodwill", "intangibles", "other_noncurrent_assets", "deferred_tax_assets",
               "accrued_liabilities", "accrued_income_taxes", "short_term_debt", "current_ltd",
               "other_lt_liabilities", "deferred_tax_liabilities")  # fmt: skip


@dataclass(frozen=True)
class ModelResult:
    cik: int
    as_of: date
    scenario: str
    assumption_set_id: str
    status: str  # the set's status: 'draft' results are not for reports (H5)
    label: str
    input_hash: str
    base_year: int
    years: tuple[int, ...]
    income_statement: pd.DataFrame  # rows IS_LINES, columns forecast years
    balance_sheet: pd.DataFrame  # rows BS_LINES, columns base year + forecast years
    cash_flow: pd.DataFrame  # rows CF_LINES, columns forecast years
    debt: pd.DataFrame  # one row per tranche, short-term tier and year
    valve: pd.DataFrame  # short-term debt and liquidity: rows VALVE_LINES, columns forecast years
    checks: pd.DataFrame  # fiscal_year, check, residual, tolerance, status
    interest_basis: str = "opening"  # "average" only for the D-006 benchmark
    buybacks: pd.DataFrame | None = None  # the authorization bridge's plan (rows PLAN_LINES), if one was given


def add_years(d: date, n: int) -> date:
    if d.month == 2 and d.day == 29 and not isleap(d.year + n):
        return date(d.year + n, 2, 28)
    return d.replace(year=d.year + n)


def tolerance(*values: float) -> float:
    return ABS_TOL + REL_TOL * max((abs(v) for v in values), default=0.0)


def _opening(history: History) -> dict[str, float]:
    y = history.base_year
    bs = {k: (history.value(k, y, 0.0) if k in OPTIONAL_BS else history.require(k, y)) for k in ASSETS + CLAIMS}
    assets, claims = sum(bs[k] for k in ASSETS), sum(bs[k] for k in CLAIMS)
    reported = (history.require("total_assets", y), history.require("total_liabilities_and_equity", y))
    for name, computed, total in (("assets", assets, reported[0]), ("claims", claims, reported[1])):
        if abs(computed - total) > tolerance(computed, total):
            raise ValueError(f"FY{y} {name} components sum to {computed!r}, reported total {total!r}: the opening "
                             "balance sheet must foot exactly")  # fmt: skip
    if abs(assets - claims) > tolerance(assets, claims):
        raise ValueError(f"FY{y} opening balance sheet does not balance: assets {assets!r}, claims {claims!r}")
    return bs


def _settle(c: dict[str, float], interest_short: float, interest_cash: float) -> dict[str, float]:
    """Everything in a year that depends on its interest: pre-tax income down to closing cash."""
    interest_net = interest_cash - c["interest_notes"] - interest_short
    pretax = c["operating_income"] + interest_net + c["other_nonoperating"]
    income_tax = -(c["tax_rate"] if pretax >= 0 else c["loss_tax_rate"]) * pretax  # J7: no loss benefit by default
    net_income = pretax + income_tax
    cfo = net_income + c["depreciation"] + c["amortization"] + c["impairment"] + c["stock_comp"] + c["wc"]
    # Scheduled debt (notes, short-term debt due at the revolver's expiry, bank borrowings not rolled over)
    # is paid before the discretionary step. The sums keep one order.
    cash_before = (c["cash_open"] + cfo + c["cfi"] + c["issued"] - c["repaid"] - c["due_at_expiry"] - c["bank_due"]
                   - c["dividends"] - c["buybacks"])  # fmt: skip
    # The year end: the revolver is the only discretionary source, and surplus repays only its draws (J5, D-042).
    min_cash, available = c["min_cash"], c["available"]
    revolver = c["revolver_mid"]
    draw = min(min_cash - cash_before, available) if cash_before < min_cash else 0.0
    repay_revolver = min(cash_before - min_cash, revolver) if cash_before > min_cash else 0.0
    step = draw - repay_revolver
    cff = (c["issued"] - c["repaid"] - c["due_at_expiry"] - c["bank_due"] + draw - repay_revolver - c["dividends"]
           - c["buybacks"])  # fmt: skip
    net_change = cfo + c["cfi"] + cff
    return dict(interest_short=interest_short, interest_cash=interest_cash, interest_net=interest_net, pretax=pretax,
                income_tax=income_tax, net_income=net_income, cfo=cfo, cash_before=cash_before, draw=draw,
                repay_revolver=repay_revolver, step=step, revolver_close=revolver + draw - repay_revolver, cff=cff,
                net_change=net_change, cash=c["cash_open"] + net_change)  # fmt: skip


def _average_balance(c: dict[str, float], short_rate: float, cash_rate: float, first: dict[str, float],
                     year: int) -> dict[str, float]:  # fmt: skip
    """Interest on average short-term debt and cash balances (the D-006 benchmark): scheduled movements
    stay time-weighted, and the year-end step counts for half the year. The closing balances depend on
    the interest, so this is a fixed point. Each pass shrinks the error by at least the factor
    max(rate) / 2 (taxes shrink it further), so it converges in a few passes.

    For a very large company one floating-point step of the interest can exceed FIXED_POINT_TOL, so a solve flips
    between two neighbouring values (L57). Guohuan's decision O9 B (D-056): once the passes are used, the solve is
    settled if its last move is within ROUNDING_ULPS units in the last place of the largest of its own amounts;
    otherwise it is refused. Every solve that settles within the passes returns at the same pass as before."""

    def interest(s: dict[str, float]) -> tuple[float, float]:
        return c["interest_short_scheduled"] + short_rate * s["step"] / 2, cash_rate * (c["cash_open"] + s["cash"]) / 2

    s = first
    for _ in range(FIXED_POINT_PASSES):
        short, cash = interest(s)
        if abs(short - s["interest_short"]) <= FIXED_POINT_TOL and abs(cash - s["interest_cash"]) <= FIXED_POINT_TOL:
            return s
        s = _settle(c, short, cash)
    short, cash = interest(s)
    move = max(abs(short - s["interest_short"]), abs(cash - s["interest_cash"]))
    largest = max(abs(c["interest_short_scheduled"]), abs(s["step"]), abs(c["cash_open"]), abs(s["cash"]), abs(short),
                  abs(cash))  # fmt: skip
    if move <= max(FIXED_POINT_TOL, ROUNDING_ULPS * math.ulp(largest)):
        return s
    raise ValueError(f"FY{year}: average-balance interest did not converge in {FIXED_POINT_PASSES} passes")


def project(
    history: History,
    aset: AssumptionSet,
    schedule: DebtSchedule,
    interest_basis: str = "opening",
    authorization: auth_bridge.Authorization | None = None,
) -> ModelResult:
    """Project `aset.horizon_years` fiscal years after the history's base year. `interest_basis`
    "average" is the D-006 benchmark (short-term debt and cash interest on average balances); the
    model's convention is "opening". With `authorization`, program and offset repurchases follow its
    plan (K4, L5); without it, they are the assumed amounts, uncapped."""
    if interest_basis not in INTEREST_BASES:
        raise ValueError(f"interest_basis must be one of {INTEREST_BASES}, not {interest_basis!r}")
    if aset.cik != history.cik:
        raise ValueError(f"assumption set is for CIK {aset.cik}, history for {history.cik}")
    if aset.as_of != history.as_of:
        raise ValueError(f"assumption set is stamped {aset.as_of}, history {history.as_of}: a model stamped D uses "
                         "the as_of:D history only")  # fmt: skip
    base = history.base_year
    base_date = history.period_end[base]
    if schedule.base_date != base_date:
        raise ValueError(f"debt schedule is at {schedule.base_date}, the opening balance sheet at {base_date}")
    bs0 = _opening(history)
    funded = sum(t.principal for t in schedule.tranches) + schedule.other_debt
    for name, expected, got in (("long-term debt", bs0["current_ltd"] + bs0["long_term_debt"], funded),
                                ("short-term debt", bs0["short_term_debt"], schedule.short_term_opening)):  # fmt: skip
        if abs(expected - got) > 1e-6:  # the M1 tie-outs make these equal to the dollar
            raise ValueError(f"debt schedule {name} {got!r} differs from the opening balance sheet {expected!r}")

    years = tuple(base + t for t in range(1, aset.horizon_years + 1))
    plan = None
    if authorization is not None:
        if (authorization.cik, authorization.base_date) != (history.cik, base_date):
            raise ValueError(f"authorization bridge is for CIK {authorization.cik} at {authorization.base_date}, the "
                             f"model for {history.cik} at {base_date}")  # fmt: skip
        plan = auth_bridge.plan(authorization, aset)
        plan.columns = list(years)
    inc = {k: {} for k in IS_LINES}
    bal = {k: {base: v} for k, v in bs0.items()}
    cfs = {k: {} for k in CF_LINES}
    val = {k: {} for k in VALVE_LINES}
    debt_rows = []
    live = list(schedule.tranches)
    tiers = {"revolver": schedule.revolver_opening, "cp": schedule.cp_opening, "bank": schedule.bank_opening}
    prev = dict(bs0)
    revenue_prev = history.require("revenue", base)
    dividends_prev = -history.value("dividends", base, 0.0)
    end_prev = base_date

    for t, year in enumerate(years, start=1):
        a = {key: aset.value(key, t) for key in (x.key for x in aset.assumptions)}
        end = add_years(base_date, t)
        days_in_year = (end - end_prev).days
        # Income statement down to operating income. Impairments are charges, each on the balance it names.
        revenue = revenue_prev * (1 + a["revenue_growth"])
        gross_profit = revenue * a["gross_margin"]
        cogs = gross_profit - revenue
        sga = -a["sga_pct_revenue"] * revenue
        charges = {line: a[key] for line, key in IMPAIRED.items()}
        impairment = sum(charges.values())
        operating_income = gross_profit + sga + a["restructuring"] - impairment + a["other_operating"]
        # Scheduled debt: maturities, re-issues and time-weighted interest.
        interest_notes = issued = repaid = notes_due = 0.0
        survivors = []
        for tr in live:
            if tr.maturity <= end:
                fraction = (tr.maturity - end_prev).days / days_in_year
                interest = tr.coupon * tr.principal * fraction
                new_principal = a["refinance_share"] * tr.principal
                repaid += tr.principal
                notes_due += tr.principal - new_principal  # the part not re-issued
                debt_rows.append((tr.instrument_id, year, tr.principal, 0.0, tr.principal, 0.0, interest, tr.coupon,
                                  tr.maturity))  # fmt: skip
                if new_principal > 0:
                    new = Tranche(f"{tr.instrument_id}/refi", new_principal, a["refinance_coupon"],
                                  add_years(tr.maturity, int(a["refinance_tenor_years"])))  # fmt: skip
                    new_interest = new.coupon * new.principal * (end - tr.maturity).days / days_in_year
                    issued += new_principal
                    interest_notes += new_interest
                    survivors.append(new)
                    debt_rows.append((new.instrument_id, year, 0.0, new_principal, 0.0, new_principal, new_interest,
                                      new.coupon, new.maturity))  # fmt: skip
            else:
                interest = tr.coupon * tr.principal
                survivors.append(tr)
                debt_rows.append((tr.instrument_id, year, tr.principal, 0.0, 0.0, tr.principal, interest, tr.coupon,
                                  tr.maturity))  # fmt: skip
            interest_notes += interest
        live = survivors
        # Short-term debt (J5, J9; D-042). On the revolver's maturity date its draws fall due, except a share
        # refinanced as a new note, and commercial paper falls due, except a share rolled over; each accrues
        # to that date on what falls due. Bank borrowings fall due at the year end, except a share rolled over.
        expiring = schedule.expires_within(end_prev, end)
        to_expiry = (schedule.expiry - end_prev).days / days_in_year if expiring else 1.0
        due = dict.fromkeys(tiers, 0.0)
        if expiring:
            due["revolver"], due["cp"] = tiers["revolver"], (1 - a["cp_rollover_after_expiry"]) * tiers["cp"]
        bank_due = (1 - a["bank_rollover_share"]) * tiers["bank"]
        mid = {k: tiers[k] - due[k] for k in tiers}
        weighted = {k: tiers[k] * to_expiry + mid[k] * (1 - to_expiry) for k in tiers}
        weighted["bank"] = tiers["bank"]  # due at the year end: a full year on the opening balance
        rates = {"revolver": a["valve_rate"], "cp": a["cp_rate"], "bank": a["bank_rate"]}
        refinanced = a["revolver_refinance_share"] * due["revolver"]
        if refinanced > 0:
            new = Tranche("revolver/refi", refinanced, a["refinance_coupon"],
                          add_years(schedule.expiry, int(a["refinance_tenor_years"])))  # fmt: skip
            new_interest = new.coupon * new.principal * (end - schedule.expiry).days / days_in_year
            issued += refinanced
            interest_notes += new_interest
            live.append(new)
            debt_rows.append((new.instrument_id, year, 0.0, refinanced, 0.0, refinanced, new_interest, new.coupon,
                              new.maturity))  # fmt: skip
        due_at_expiry = due["revolver"] + due["cp"]
        principal_due_gross = repaid + (tiers["revolver"] + tiers["cp"] if expiring else 0.0) + tiers["bank"]
        rolled = (
            (repaid - notes_due)
            + refinanced
            + (tiers["cp"] - due["cp"] if expiring else 0.0)
            + (tiers["bank"] - bank_due)
        )
        # Operating balance sheet and the other flows: none of them depends on the year's interest.
        receivables = a["dso_days"] / DAYS * revenue
        inventory = a["dio_days"] / DAYS * -cogs
        prepaid = a["prepaid_pct_revenue"] * revenue
        payables = a["dpo_days"] / DAYS * -cogs
        accrued = a["accrued_pct_revenue"] * revenue
        capex = a["capex_pct_revenue"] * revenue
        depreciation = a["depreciation_rate"] * prev["ppe_net"]
        amortization = a["amortization"]
        long_lived = {
            "ppe_net": prev["ppe_net"] + capex - depreciation - charges["ppe_net"],
            "intangibles": prev["intangibles"] - amortization - charges["intangibles"],
            "goodwill": prev["goodwill"] - charges["goodwill"],
        }
        for line, closing in long_lived.items():
            if closing < -tolerance(prev[line], closing):
                raise ValueError(f"FY{year}: the set drives {line} from {prev[line]!r} to {closing!r} $m; a "
                                 "charge above the carrying balance is refused, not capped (J4, J7; D-039, "
                                 "D-040)")  # fmt: skip
        stock_comp = a["stock_comp_pct_revenue"] * revenue
        dividends = dividends_prev * (1 + a["dividend_growth"])
        if plan is None:
            buybacks = a["buybacks_program"] + a["buybacks_offset"]
        else:
            buybacks = plan.loc["program", year] + plan.loc["offset", year]
        changes = {
            "change_receivables": prev["accounts_receivable"] - receivables,
            "change_inventory": prev["inventory"] - inventory,
            "change_prepaid": prev["prepaid_other_current"] - prepaid,
            "change_payables": payables - prev["accounts_payable"],
            "change_accrued": accrued - prev["accrued_liabilities"],
        }
        cfi = -capex
        min_cash = a["min_cash"]
        capacity = schedule.capacity_at(end)
        available = max(0.0, capacity - mid["revolver"] - mid["cp"])  # commercial paper uses the backstop
        ctx = dict(interest_notes=interest_notes, operating_income=operating_income,
                   other_nonoperating=a["other_nonoperating"], tax_rate=a["tax_rate"],
                   loss_tax_rate=a["loss_tax_benefit_rate"], depreciation=depreciation, amortization=amortization,
                   impairment=impairment, stock_comp=stock_comp, wc=sum(changes.values()), cash_open=prev["cash"],
                   cfi=cfi, issued=issued, repaid=repaid, due_at_expiry=due_at_expiry, bank_due=bank_due,
                   dividends=dividends, buybacks=buybacks, min_cash=min_cash, available=available,
                   revolver_mid=mid["revolver"],
                   interest_short_scheduled=(rates["revolver"] * weighted["revolver"] + rates["cp"] * weighted["cp"]
                                             + rates["bank"] * weighted["bank"]))  # fmt: skip
        # Interest on short-term debt and on cash: opening balances, or the average-balance benchmark (D-006).
        s = _settle(ctx, ctx["interest_short_scheduled"], a["cash_rate"] * prev["cash"])
        if interest_basis == "average":
            s = _average_balance(ctx, a["valve_rate"], a["cash_rate"], s, year)
        interest_short, interest_cash, interest_net = s["interest_short"], s["interest_cash"], s["interest_net"]
        pretax, income_tax, net_income, cfo = s["pretax"], s["income_tax"], s["net_income"], s["cfo"]
        cash_before, draw, cff, net_change, cash = s["cash_before"], s["draw"], s["cff"], s["net_change"], s["cash"]
        repay = s["repay_revolver"]
        closing = {"revolver": s["revolver_close"], "cp": mid["cp"], "bank": tiers["bank"] - bank_due}
        # Each tier's row in the debt table; on average balances the year-end step counts for half the year.
        half = 0.5 if interest_basis == "average" else 0.0
        for k, instrument in TIER_IDS.items():
            drawn, swept = (draw, repay) if k == "revolver" else (0.0, 0.0)
            interest = rates[k] * (weighted[k] + half * (drawn - swept))
            paid = due[k] + swept + (bank_due if k == "bank" else 0.0)
            debt_rows.append((instrument, year, tiers[k], drawn, paid, closing[k], interest, rates[k],
                              schedule.expiry if k == "revolver" else None))  # fmt: skip
        # Debt split: principal due within the next year is current.
        next_end = add_years(base_date, t + 1)
        current_ltd = sum(tr.principal for tr in live if tr.maturity <= next_end)
        long_term_debt = sum(tr.principal for tr in live) - current_ltd + schedule.other_debt
        equity = prev["total_equity"] + net_income - dividends - buybacks + stock_comp

        short_term_debt = closing["revolver"] + closing["cp"] + closing["bank"]
        now = dict(prev)  # held-flat lines carry over
        now.update(cash=cash, accounts_receivable=receivables, inventory=inventory, prepaid_other_current=prepaid,
                   **long_lived, accounts_payable=payables, accrued_liabilities=accrued,
                   short_term_debt=short_term_debt, current_ltd=current_ltd, long_term_debt=long_term_debt,
                   total_equity=equity)  # fmt: skip
        for k, v in now.items():
            bal[k][year] = v
        for k, v in dict(revenue=revenue, cogs=cogs, gross_profit=gross_profit, sga=sga,
                         restructuring=a["restructuring"], impairment=-impairment,
                         other_operating=a["other_operating"], operating_income=operating_income,
                         interest_expense_notes=-interest_notes, interest_expense_short_term=-interest_short,
                         interest_income_cash=interest_cash, interest_net=interest_net,
                         other_nonoperating=a["other_nonoperating"], pretax_income=pretax, income_tax=income_tax,
                         net_income=net_income).items():  # fmt: skip
            inc[k][year] = v
        flow = dict(net_income=net_income, depreciation=depreciation, amortization=amortization,
                    **{key: charges[line] for line, key in IMPAIRED.items()},
                    stock_comp=stock_comp, **changes, cfo=cfo, capex=-capex, cfi=cfi, ltd_issued=issued,
                    ltd_repaid=-repaid,
                    short_term_net=-due_at_expiry - bank_due + draw - repay,
                    dividends=-dividends, buybacks=-buybacks, cff=cff, net_change_cash=net_change,
                    cash_begin=prev["cash"], cash_end=cash)  # fmt: skip
        for k, v in flow.items():
            cfs[k][year] = v
        # Liquidity counts committed capacity only: bank lines are not committed (L54).
        undrawn = max(0.0, capacity - closing["revolver"] - closing["cp"])
        debt_due = notes_due + (due_at_expiry - refinanced) + bank_due  # not re-issued, refinanced or rolled (J9)
        # Only capacity still drawable at the year end counts; in the revolver's last year that is none.
        resources = prev["cash"] + cfo + cfi + available  # before any distribution (J9)
        valve_year = dict(revolver_opening=tiers["revolver"], cp_opening=tiers["cp"], bank_opening=tiers["bank"],
                          due_at_expiry=due_at_expiry, bank_due=bank_due, capacity=capacity, available=available,
                          cash_before_valve=cash_before, min_cash=min_cash, draw=draw, repay_revolver=repay,
                          revolver_closing=closing["revolver"], cp_closing=closing["cp"], bank_closing=closing["bank"],
                          undrawn_committed=undrawn, liquidity=cash + undrawn, principal_due_gross=principal_due_gross,
                          refinanced_or_rolled=rolled, debt_due=debt_due,
                          debt_service_shortfall=max(0.0, debt_due - max(0.0, resources)),
                          min_cash_shortfall=max(0.0, min_cash - cash), funding_gap=max(0.0, -cash))  # fmt: skip
        for k, v in valve_year.items():
            val[k][year] = v
        prev, revenue_prev, dividends_prev, end_prev, tiers = now, revenue, dividends, end, closing

    by_year = {y: {k: bal[k][y] for k in bal} for y in (base, *years)}
    for col in by_year.values():
        col["total_current_assets"] = sum(col[k] for k in CURRENT_ASSETS)
        col["total_assets"] = sum(col[k] for k in ASSETS)
        col["total_current_liabilities"] = sum(col[k] for k in CURRENT_LIABILITIES)
        col["total_liabilities"] = col["total_current_liabilities"] + sum(col[k] for k in NONCURRENT_LIABILITIES)
        col["total_liabilities_and_equity"] = col["total_liabilities"] + col["total_equity"]
    flows = {y: {k: cfs[k][y] for k in CF_LINES} for y in years}
    valves = {y: {k: val[k][y] for k in VALVE_LINES} for y in years}
    checks = run_checks(by_year, flows, valves, base, years)
    balance_sheet = pd.DataFrame(by_year).reindex(index=list(BS_LINES))
    income_statement = pd.DataFrame(inc).T.reindex(index=list(IS_LINES), columns=list(years))
    cash_flow = pd.DataFrame(flows).reindex(index=list(CF_LINES))
    valve = pd.DataFrame(valves).reindex(index=list(VALVE_LINES))
    debt = pd.DataFrame(debt_rows, columns=["instrument_id", "fiscal_year", "opening", "issued", "repaid", "closing",
                                            "interest", "coupon", "maturity"])  # fmt: skip
    input_hash = hashlib.sha256("|".join([ENGINE_VERSION, aset.set_id, history.fingerprint(),
                                          schedule.fingerprint(), interest_basis,
                                          authorization.fingerprint() if authorization else "uncapped"]).encode()
                            ).hexdigest()  # fmt: skip
    return ModelResult(history.cik, aset.as_of, aset.scenario, aset.set_id, aset.status, aset.label, input_hash, base,
                       years, income_statement, balance_sheet, cash_flow, debt, valve, checks,
                       interest_basis, plan)  # fmt: skip


def run_checks(bs: dict, cf: dict, valve: dict, base: int, years: tuple[int, ...]) -> pd.DataFrame:
    """Identity and roll-forward residuals per forecast year, recomputed from the output statements
    (`bs`, `cf`, `valve`: fiscal year -> line -> value)."""
    rows = []

    def add(year: int, name: str, computed: float, expected: float) -> None:
        residual, tol = computed - expected, tolerance(computed, expected)
        rows.append((year, name, residual, tol, "pass" if abs(residual) <= tol else "fail"))

    for prev_year, year in zip((base, *years), years, strict=False):
        b, p, c, v = bs[year], bs[prev_year], cf[year], valve[year]
        debt_now = b["short_term_debt"] + b["current_ltd"] + b["long_term_debt"]
        debt_prev = p["short_term_debt"] + p["current_ltd"] + p["long_term_debt"]
        wc_flows = sum(c[k] for k in ("change_receivables", "change_inventory", "change_prepaid", "change_payables",
                                      "change_accrued"))  # fmt: skip
        wc_balances = (sum(p[k] - b[k] for k in ("accounts_receivable", "inventory", "prepaid_other_current"))
                       + sum(b[k] - p[k] for k in ("accounts_payable", "accrued_liabilities")))  # fmt: skip
        add(year, "bs_identity", b["total_assets"], b["total_liabilities_and_equity"])
        add(year, "cf_internal", c["net_change_cash"], c["cfo"] + c["cfi"] + c["cff"])
        add(year, "cash_rollforward", b["cash"], p["cash"] + c["net_change_cash"])
        add(year, "ppe_rollforward", b["ppe_net"], p["ppe_net"] - c["capex"] - c["depreciation"] - c["impairment_ppe"])
        add(year, "intangibles_rollforward", b["intangibles"],
            p["intangibles"] - c["amortization"] - c["impairment_intangibles"])  # fmt: skip
        add(year, "goodwill_rollforward", b["goodwill"], p["goodwill"] - c["impairment_goodwill"])
        add(
            year,
            "equity_rollforward",
            b["total_equity"],
            p["total_equity"] + c["net_income"] + c["dividends"] + c["buybacks"] + c["stock_comp"],
        )
        add(year, "debt_rollforward", debt_now, debt_prev + c["ltd_issued"] + c["ltd_repaid"] + c["short_term_net"])
        add(year, "nwc_link", wc_flows, wc_balances)
        non_cash = c["depreciation"] + c["amortization"] + sum(c[k] for k in IMPAIRED.values()) + c["stock_comp"]
        add(year, "ni_to_cfo", c["cfo"], c["net_income"] + non_cash + wc_flows)
        # Short-term debt (J5, J9; D-042), recomputed from the published rows.
        short_now = v["revolver_closing"] + v["cp_closing"] + v["bank_closing"]
        add(year, "short_term_tiers", b["short_term_debt"], short_now)
        negative = sum(max(0.0, -v[k]) for k in ("revolver_closing", "cp_closing", "bank_closing"))
        add(year, "draws_within_capacity", negative + max(0.0, v["draw"] - v["available"]), 0.0)
        undrawn = max(0.0, v["capacity"] - v["revolver_closing"] - v["cp_closing"])
        add(year, "liquidity_reported", v["liquidity"], b["cash"] + undrawn)
        tol = tolerance(b["cash"], v["min_cash"])
        short = b["cash"] < v["min_cash"] - tol and undrawn > tol
        idle = b["cash"] > v["min_cash"] + tol and v["revolver_closing"] > tol
        add(year, "revolver_used_before_shortfall", min(v["min_cash"] - b["cash"], undrawn) if short else 0.0, 0.0)
        add(year, "draws_repaid_from_surplus", min(b["cash"] - v["min_cash"], v["revolver_closing"]) if idle else 0.0,
            0.0)  # fmt: skip
        add(year, "funding_gap_reported", v["funding_gap"], max(0.0, -b["cash"]))
        # Issuance only refinances maturing debt, so the net due follows from the cash flow.
        due = -c["ltd_repaid"] - c["ltd_issued"] + v["due_at_expiry"] + v["bank_due"]
        add(year, "debt_due_reported", v["debt_due"], due)
        add(year, "principal_due_split", v["principal_due_gross"] - v["refinanced_or_rolled"], v["debt_due"])
        resources = c["cash_begin"] + c["cfo"] + c["cfi"] + v["available"]
        add(year, "debt_service_shortfall_reported", v["debt_service_shortfall"], max(0.0, due - max(0.0, resources)))
    return pd.DataFrame(rows, columns=["fiscal_year", "check", "residual", "tolerance", "status"])
