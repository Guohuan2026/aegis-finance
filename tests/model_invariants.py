"""The M2 invariants (VALIDATION §2, E3), recomputed from a projection's published tables.

`measure` uses the published tables, the debt schedule and the assumption values, and nothing else: not the
engine's own checks, its line lists, its tolerance or its date arithmetic. So the seeded tests
(test_model_invariants.py) and the Hypothesis suite (test_model_hypothesis.py) hold the engine to an
independent recomputation. Sums are compared within VALIDATION §3's tolerance; a value the model only copies,
or takes as a minimum or a maximum, is compared exactly. The scenario templates of both suites are here too.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from model_support import BASE_ITEMS

from aegis.model.schedules import DebtSchedule

TOL_ABS, TOL_REL = 1e-6, 1e-12  # VALIDATION §3: $1 and 1e-12, in $ millions
HORIZON = 5
TEMPLATES = {  # driver: (low, high) per scenario template
    "bear": {"revenue_growth": (-0.30, 0.02), "gross_margin": (0.05, 0.40), "buybacks_program": (0.0, 400.0)},
    "base": {"revenue_growth": (-0.02, 0.08), "gross_margin": (0.30, 0.50), "buybacks_program": (0.0, 150.0)},
    "bull": {"revenue_growth": (0.05, 0.40), "gross_margin": (0.45, 0.65), "buybacks_program": (0.0, 50.0)},
}
# Charges stay inside the synthetic carrying balances over five years (intangibles 50: 5 x (6 + 4); goodwill
# 100: 5 x 15; PP&E 500 never falls below 57 at the extremes), so every generated set projects. Charges
# above a balance are refused, not capped (J4, K2); the refusal tests of both suites cover it.
COMMON = {
    "sga_pct_revenue": (0.10, 0.35), "restructuring": (-20.0, 5.0), "impairment_goodwill": (0.0, 15.0),
    "impairment_intangibles": (0.0, 4.0), "impairment_ppe": (0.0, 20.0), "other_operating": (-30.0, 5.0),
    "other_nonoperating": (-20.0, 10.0), "tax_rate": (0.0, 0.40), "loss_tax_benefit_rate": (0.0, 0.40),
    "dso_days": (0.0, 90.0), "dio_days": (0.0, 200.0), "dpo_days": (0.0, 150.0), "prepaid_pct_revenue": (0.0, 0.08),
    "accrued_pct_revenue": (0.0, 0.10), "capex_pct_revenue": (0.0, 0.12), "depreciation_rate": (0.0, 0.25),
    "amortization": (0.0, 6.0), "stock_comp_pct_revenue": (0.0, 0.03), "dividend_growth": (-0.5, 0.3),
    "min_cash": (0.0, 300.0), "valve_rate": (0.0, 0.12), "cash_rate": (0.0, 0.06), "refinance_share": (0.0, 1.0),
    "refinance_coupon": (0.0, 0.10), "revolver_refinance_share": (0.0, 1.0), "cp_rollover_after_expiry": (0.0, 1.0),
    "bank_rollover_share": (0.0, 1.0), "cp_rate": (0.0, 0.12), "bank_rate": (0.0, 0.12),
}  # fmt: skip
IMPAIRMENTS = ("impairment_goodwill", "impairment_intangibles", "impairment_ppe")
SHARES = ("refinance_share", "revolver_refinance_share", "cp_rollover_after_expiry", "bank_rollover_share")
TIERS = ("revolver", "cp", "bank")

# The statements' lines, stated here rather than taken from the engine.
CURRENT_ASSETS = ("cash", "accounts_receivable", "inventory", "prepaid_other_current")
ASSETS = (*CURRENT_ASSETS, "ppe_net", "goodwill", "intangibles", "other_noncurrent_assets", "deferred_tax_assets")
CURRENT_LIABILITIES = ("accounts_payable", "accrued_liabilities", "accrued_income_taxes", "short_term_debt",
                       "current_ltd")  # fmt: skip
LIABILITIES = (*CURRENT_LIABILITIES, "long_term_debt", "other_lt_liabilities", "deferred_tax_liabilities")
DEBT = ("short_term_debt", "current_ltd", "long_term_debt")
HELD_FLAT = ("other_noncurrent_assets", "deferred_tax_assets", "accrued_income_taxes", "other_lt_liabilities",
             "deferred_tax_liabilities")  # fmt: skip
TIER_ROWS = {"revolver": "revolver", "commercial_paper": "cp", "bank_borrowings": "bank"}  # debt-table id -> tier
TIER_RATES = {"revolver": "valve_rate", "cp": "cp_rate", "bank": "bank_rate"}


@dataclass(frozen=True)
class Violation:
    year: int
    name: str
    computed: object
    expected: object


def tolerance(*values: float) -> float:
    return TOL_ABS + TOL_REL * max((abs(v) for v in values), default=0.0)


def close(a: float, b: float) -> bool:
    return abs(a - b) <= tolerance(a, b)


def size(x: float) -> float:
    """The magnitude a value brings to the arithmetic: its tracked scale, else its absolute value; 0 for a NaN or an
    infinity, so that neither ever widens a tolerance."""
    scale = getattr(x, "scale", abs(x))
    return scale if math.isfinite(scale) else 0.0


class Amount(float):
    """A published amount that remembers the largest magnitude in the arithmetic that formed it. A floating-point
    result is exact only to a step proportional to that magnitude, so a subtotal that is small next to its parts
    can differ from them by more than $1 at an absurd size (a gross profit of $15.6bn on $29.5 quadrillion of
    revenue: one step of revenue is $3.81). Each reconciliation therefore takes the relative part of the VALIDATION
    §3 tolerance on its own operands too, never on unrelated amounts (D-044, O12 as amended by Codex; L58)."""

    scale: float

    def __new__(cls, value: float, scale: float = 0.0) -> Amount:
        x = super().__new__(cls, value)
        x.scale = max(scale, abs(x)) if math.isfinite(x) else 0.0
        return x

    def __add__(self, other):
        if not isinstance(other, int | float):
            return NotImplemented
        return Amount(float(self) + float(other), max(size(self), size(other)))

    __radd__ = __add__

    def __sub__(self, other):
        if not isinstance(other, int | float):
            return NotImplemented
        return Amount(float(self) - float(other), max(size(self), size(other)))

    def __rsub__(self, other):
        if not isinstance(other, int | float):
            return NotImplemented
        return Amount(float(other) - float(self), max(size(self), size(other)))

    def __mul__(self, other):
        if not isinstance(other, int | float):
            return NotImplemented
        return Amount(float(self) * float(other), max(size(self) * abs(other), abs(self) * size(other)))

    __rmul__ = __mul__

    def __truediv__(self, other):
        if not isinstance(other, int | float):
            return NotImplemented
        return Amount(float(self) / float(other), size(self) / abs(other))

    def __neg__(self) -> Amount:
        return Amount(-float(self), self.scale)

    def __pos__(self) -> Amount:
        return self


def amounts(columns: dict) -> dict:
    """The published columns ({column: {line: value}}) with every float tracked as an Amount."""
    return {
        col: {k: Amount(v) if isinstance(v, float) else v for k, v in rows.items()} for col, rows in columns.items()
    }


def year_end(base_date: date, t: int) -> date:
    """The end of forecast year t (0: the base date, a 31 December, so every year end is one)."""
    assert (base_date.month, base_date.day) == (12, 31)
    return base_date.replace(year=base_date.year + t)


def years_later(d: date, n: int) -> date:
    """The same day n years later; 28 February for a 29 February in a year that has none."""
    try:
        return d.replace(year=d.year + n)
    except ValueError:
        return date(d.year + n, 2, 28)


def measure(m, schedule: DebtSchedule, values: dict, auth=None) -> tuple[list[Violation], dict[str, float]]:
    """Every invariant the projection breaks, and the largest residual of each compared sum. `auth` is the
    repurchase bridge, if the run has one."""
    found: list[Violation] = []
    worst: dict[str, float] = {}

    def allow(*values: float) -> float:  # VALIDATION §3, with each value's own operands (O12)
        return TOL_ABS + TOL_REL * max((max(abs(v), size(v)) for v in values), default=0.0)

    def equal(name: str, computed: float, expected: float) -> None:
        residual = abs(computed - expected)
        worst[name] = max(worst.get(name, 0.0), residual)
        if not residual <= allow(computed, expected):  # written so that a NaN fails
            found.append(Violation(year, name, computed, expected))

    def exact(name: str, computed, expected) -> None:
        if computed != expected:
            found.append(Violation(year, name, computed, expected))

    def at_most(name: str, value: float, bound: float, slack: float | None = None) -> None:
        if not value <= bound + (allow(value, bound) if slack is None else slack):
            found.append(Violation(year, name, value, bound))

    def driver(key: str) -> float:
        x = values.get(key, BASE_ITEMS[key])
        return x[t - 1] if isinstance(x, list | tuple) else x

    bs, inc, cf, valve = (amounts(x.to_dict()) for x in (m.balance_sheet, m.income_statement, m.cash_flow, m.valve))
    plan = None if m.buybacks is None else amounts(m.buybacks.to_dict())
    table: dict[int, list] = {}
    for row in m.debt.itertuples(index=False):
        row = row._replace(**{f: Amount(x) for f, x in zip(row._fields, row, strict=True) if isinstance(x, float)})
        table.setdefault(row.fiscal_year, []).append(row)
    average = 0.5 if m.interest_basis == "average" else 0.0
    balances = {tr.instrument_id: tr.principal for tr in schedule.tranches}  # notes outstanding, by instrument
    terms = {tr.instrument_id: (tr.coupon, tr.maturity) for tr in schedule.tranches}
    budget = 0.0 if auth is None else sum(a.amount for a in auth.programs if a.approved is None)
    expired = False
    for year in (m.base_year, *m.years):  # the identity and the published totals, from the opening balance sheet on
        b = bs[year]
        equal("bs_identity", sum(b[k] for k in ASSETS), sum(b[k] for k in LIABILITIES) + b["total_equity"])
        equal("bs_totals", b["total_current_assets"], sum(b[k] for k in CURRENT_ASSETS))
        equal("bs_totals", b["total_assets"], sum(b[k] for k in ASSETS))
        equal("bs_totals", b["total_current_liabilities"], sum(b[k] for k in CURRENT_LIABILITIES))
        equal("bs_totals", b["total_liabilities"], sum(b[k] for k in LIABILITIES))
        equal("bs_totals", b["total_liabilities_and_equity"], b["total_liabilities"] + b["total_equity"])
    for t, (prev, year) in enumerate(zip((m.base_year, *m.years), m.years, strict=False), start=1):
        b, p, i, c, v = bs[year], bs[prev], inc[year], cf[year], valve[year]
        start, end = year_end(schedule.base_date, t - 1), year_end(schedule.base_date, t)
        days = (end - start).days
        expiring = schedule.expiry is not None and start < schedule.expiry <= end
        before = (schedule.expiry - start).days / days if expiring else 1.0  # the share of the year to the maturity
        expired = expired or expiring

        for k in HELD_FLAT:
            exact("held_flat", b[k], bs[m.base_year][k])

        # Income statement: every subtotal, and the tax (J7: the loss rate in a loss year).
        equal("income_statement", i["gross_profit"], i["revenue"] + i["cogs"])
        equal("income_statement", i["operating_income"], i["gross_profit"] + i["sga"] + i["restructuring"]
              + i["impairment"] + i["other_operating"])  # fmt: skip
        equal("income_statement", i["interest_net"], i["interest_expense_notes"] + i["interest_expense_short_term"]
              + i["interest_income_cash"])  # fmt: skip
        equal("income_statement", i["pretax_income"], i["operating_income"] + i["interest_net"]
              + i["other_nonoperating"])  # fmt: skip
        equal("income_statement", i["net_income"], i["pretax_income"] + i["income_tax"])
        equal("income_statement", i["impairment"], -sum(c[k] for k in IMPAIRMENTS))
        rate = driver("tax_rate") if i["pretax_income"] >= 0 else driver("loss_tax_benefit_rate")
        equal("income_tax", i["income_tax"], -rate * i["pretax_income"])

        # Cash flow: its sums, net income to CFO, and the working-capital lines against the balance sheet.
        wc = {
            "change_receivables": p["accounts_receivable"] - b["accounts_receivable"],
            "change_inventory": p["inventory"] - b["inventory"],
            "change_prepaid": p["prepaid_other_current"] - b["prepaid_other_current"],
            "change_payables": b["accounts_payable"] - p["accounts_payable"],
            "change_accrued": b["accrued_liabilities"] - p["accrued_liabilities"],
        }
        for k, change in wc.items():
            equal("nwc_link", c[k], change)
        non_cash = c["depreciation"] + c["amortization"] + sum(c[k] for k in IMPAIRMENTS) + c["stock_comp"]
        exact("ni_to_cfo", c["net_income"], i["net_income"])
        equal("ni_to_cfo", c["cfo"], i["net_income"] + non_cash + sum(wc.values()))
        exact("cf_sums", c["cfi"], c["capex"])
        equal("cf_sums", c["cff"], c["ltd_issued"] + c["ltd_repaid"] + c["short_term_net"] + c["dividends"]
              + c["buybacks"])  # fmt: skip
        equal("cf_sums", c["net_change_cash"], c["cfo"] + c["cfi"] + c["cff"])

        # Roll-forwards.
        equal("cash_rollforward", b["cash"], p["cash"] + c["cfo"] + c["cfi"] + c["cff"])
        exact("cash_rollforward", c["cash_begin"], p["cash"])
        exact("cash_rollforward", c["cash_end"], b["cash"])
        equal("debt_rollforward", sum(b[k] - p[k] for k in DEBT), c["ltd_issued"] + c["ltd_repaid"]
              + c["short_term_net"])  # fmt: skip
        equal("equity_rollforward", b["total_equity"] - p["total_equity"],
              i["net_income"] + c["dividends"] + c["buybacks"] + c["stock_comp"])  # fmt: skip
        equal("ppe_rollforward", b["ppe_net"] - p["ppe_net"], -c["capex"] - c["depreciation"] - c["impairment_ppe"])
        equal("intangibles_rollforward", b["intangibles"] - p["intangibles"],
              -c["amortization"] - c["impairment_intangibles"])  # fmt: skip
        equal("goodwill_rollforward", b["goodwill"] - p["goodwill"], -c["impairment_goodwill"])
        for k in ("ppe_net", "intangibles", "goodwill"):
            at_most("no_negative_asset", -b[k], 0.0, slack=allow(p[k], b[k]))

        # Notes, by instrument: each row rolls forward on fixed terms, a maturing note is repaid in full,
        # interest runs to the maturity and from a re-issue, and issuance only refinances (no new money).
        notes = [r for r in table[year] if r.instrument_id not in TIER_ROWS]
        interest = matured = 0.0
        for r in notes:
            due = r.opening if start < r.maturity <= end else 0.0
            if r.issued > 0:
                parent = r.instrument_id.removesuffix("/refi")
                since = schedule.expiry if parent == "revolver" else terms.get(parent, (0.0, None))[1]
                exact("issuance_only_refinances", since is not None and start < since <= end, True)
                since = since or end
                terms[r.instrument_id] = (driver("refinance_coupon"),
                                          years_later(since, int(driver("refinance_tenor_years"))))  # fmt: skip
                exact("note_rows", r.opening, 0.0)
                equal("note_interest", r.interest, r.coupon * r.issued * (end - since).days / days)
            else:
                exact("note_rows", r.opening, balances.pop(r.instrument_id, 0.0))
                equal("note_interest", r.interest, r.coupon * r.opening * (min(r.maturity, end) - start).days / days)
            exact("note_terms", (r.coupon, r.maturity), terms[r.instrument_id])
            exact("note_rows", r.repaid, due)
            equal("note_rows", r.closing, r.opening + r.issued - due)
            interest, matured = interest + r.interest, matured + due
        equal("note_rows", sum(balances.values()), 0.0)  # no note disappears from the table
        balances = {r.instrument_id: r.closing for r in notes if r.closing != 0.0}
        equal("note_interest", -i["interest_expense_notes"], interest)
        equal("notes_repaid", -c["ltd_repaid"], matured)
        refinanced = driver("revolver_refinance_share") * v["revolver_opening"] if expiring else 0.0
        reissued = driver("refinance_share") * matured
        equal("issuance_only_refinances", c["ltd_issued"], reissued + refinanced)
        equal("issuance_only_refinances", c["ltd_issued"], sum(r.issued for r in notes))
        equal("notes_on_balance_sheet", b["current_ltd"] + b["long_term_debt"],
              sum(r.closing for r in notes) + schedule.other_debt)  # fmt: skip
        next_end = year_end(schedule.base_date, t + 1)
        equal("current_portion", b["current_ltd"], sum(r.closing for r in notes if r.maturity <= next_end))

        # The three short-term tiers (J5, J9; D-042) and their rows in the debt table.
        equal("short_term_tiers", b["short_term_debt"], sum(v[f"{k}_closing"] for k in TIERS))
        for k in TIERS:
            opening = getattr(schedule, f"{k}_opening") if t == 1 else valve[prev][f"{k}_closing"]
            exact("short_term_tiers", v[f"{k}_opening"], opening)
            at_most("no_negative_tier", -v[f"{k}_closing"], 0.0, 0.0)
        # Commercial paper moves only at the maturity; bank borrowings fall due per their rollover share.
        cp_due = (1 - driver("cp_rollover_after_expiry")) * v["cp_opening"] if expiring else 0.0
        bank_due = (1 - driver("bank_rollover_share")) * v["bank_opening"]
        revolver_due = v["revolver_opening"] if expiring else 0.0
        equal("due_at_expiry", v["due_at_expiry"], revolver_due + cp_due)
        equal("cp_moves_only_at_expiry", v["cp_closing"], v["cp_opening"] - cp_due)
        equal("bank_due", v["bank_due"], bank_due)
        equal("bank_due", v["bank_closing"], v["bank_opening"] - bank_due)
        if not expiring:
            exact("due_at_expiry", v["due_at_expiry"], 0.0)
            exact("cp_moves_only_at_expiry", v["cp_closing"], v["cp_opening"])

        # The revolver stays within its commitment: none from its maturity on, and a draw never takes it above.
        live = schedule.expiry is None or end < schedule.expiry
        capacity = schedule.capacity if live else 0.0
        revolver_mid = v["revolver_opening"] - revolver_due
        exact("capacity", v["capacity"], capacity)
        equal("capacity", v["available"], max(0.0, capacity - revolver_mid - (v["cp_opening"] - cp_due)))
        at_most("draw_within_commitment", v["draw"], v["available"], 0.0)
        at_most("draw_within_commitment", -v["draw"], 0.0, 0.0)
        at_most("draw_within_commitment", v["revolver_closing"], max(revolver_mid, capacity - v["cp_closing"]))
        # VALIDATION §2's [0, available commitment], now that opening draws above it are refused (O8 B, D-056).
        at_most("revolver_within_commitment", v["revolver_closing"], capacity)
        at_most("revolver_within_commitment", -v["revolver_closing"], 0.0, 0.0)
        if expired:
            exact("no_draws_after_expiry", v["revolver_closing"], 0.0)
        equal("revolver_step", v["revolver_closing"], revolver_mid + v["draw"] - v["repay_revolver"])
        at_most("revolver_step", -v["repay_revolver"], 0.0, 0.0)
        exact("revolver_step", min(v["draw"], v["repay_revolver"]), 0.0)  # never both in one year
        equal("short_term_net", c["short_term_net"], v["draw"] - v["repay_revolver"] - revolver_due - cp_due - bank_due)

        # No fabricated funding: cash below the minimum only with no commitment left; surplus only with no
        # draws left; a draw never above the need; the gap and the shortfall are reported as they are.
        undrawn = max(0.0, capacity - v["revolver_closing"] - v["cp_closing"])
        short, surplus = max(0.0, v["min_cash"] - b["cash"]), max(0.0, b["cash"] - v["min_cash"])
        exact("min_cash", v["min_cash"], driver("min_cash"))
        equal("cash_before_valve", v["cash_before_valve"], b["cash"] - v["draw"] + v["repay_revolver"])
        at_most("shortfall_only_without_capacity", min(short, undrawn), 0.0)
        if surplus > allow(b["cash"], v["min_cash"]):
            exact("surplus_only_without_draws", v["revolver_closing"], 0.0)
        at_most("draw_only_to_the_minimum", min(v["draw"], surplus), 0.0)
        at_most("repay_only_from_surplus", min(v["repay_revolver"], short), 0.0)
        equal("liquidity", v["undrawn_committed"], undrawn)
        equal("liquidity", v["liquidity"], b["cash"] + undrawn)
        exact("gap_reported", v["funding_gap"], max(0.0, -b["cash"]))
        exact("gap_reported", v["min_cash_shortfall"], short)

        # Debt due: gross principal, the part re-issued, refinanced or rolled, and the shortfall (L3).
        gross = matured + v["bank_opening"] + (v["revolver_opening"] + v["cp_opening"] if expiring else 0.0)
        rolled = reissued + refinanced + (v["bank_opening"] - bank_due)
        rolled += v["cp_opening"] - cp_due if expiring else 0.0
        equal("debt_due", v["principal_due_gross"], gross)
        equal("debt_due", v["refinanced_or_rolled"], rolled)
        equal("debt_due", v["debt_due"], gross - rolled)
        resources = p["cash"] + c["cfo"] + c["cfi"] + v["available"]
        equal("debt_service_shortfall", v["debt_service_shortfall"], max(0.0, v["debt_due"] - max(0.0, resources)))
        at_most("debt_service_shortfall", -v["debt_service_shortfall"], 0.0, 0.0)
        at_most("debt_service_shortfall", v["debt_service_shortfall"], v["debt_due"], 0.0)
        at_most("debt_service_shortfall", v["debt_service_shortfall"], v["funding_gap"], allow(v["debt_due"]))

        # Interest on cash and short-term debt: scheduled movements time-weighted; on average balances (the
        # D-006 benchmark) the year-end step counts for half the year, so it is a fixed point.
        weighted = {
            "revolver": v["revolver_opening"] * before + revolver_mid * (1 - before)
            + average * (v["draw"] - v["repay_revolver"]),
            "cp": v["cp_opening"] * before + v["cp_closing"] * (1 - before),
            "bank": v["bank_opening"],
        }  # fmt: skip
        rows = {TIER_ROWS[r.instrument_id]: r for r in table[year] if r.instrument_id in TIER_ROWS}
        for k in TIERS:
            r = rows[k]
            exact("tier_rows", (r.opening, r.closing), (v[f"{k}_opening"], v[f"{k}_closing"]))
            equal("tier_rows", r.closing, r.opening + r.issued - r.repaid)
            exact("tier_rows", r.issued, v["draw"] if k == "revolver" else 0.0)
            exact("tier_rows", r.coupon, driver(TIER_RATES[k]))
            exact("tier_rows", r.maturity, schedule.expiry if k == "revolver" else None)
            equal("short_term_interest", r.interest, driver(TIER_RATES[k]) * weighted[k])
        equal("short_term_interest", -i["interest_expense_short_term"], sum(r.interest for r in rows.values()))
        cash = p["cash"] + average * (b["cash"] - p["cash"])
        equal("cash_interest", i["interest_income_cash"], driver("cash_rate") * cash)

        # Repurchases: as assumed, or the bridge's plan (J6, K4, L5): what is assumed, at least what is already
        # disclosed, and never program purchases above what is authorized.
        program, offset = driver("buybacks_program"), driver("buybacks_offset")
        if plan is None:
            equal("buybacks", -c["buybacks"], program + offset)
        else:
            x = plan[year]
            known = next((k for k in auth.known if k.year == t), None)
            floors = (known.program, known.offset) if known else (0.0, 0.0)
            new = driver("buyback_new_authorization")
            new = new if new > 1e-6 else 0.0  # one cutoff: the bridge's $1, for the row and the budget (O10, D-056)
            added = sum(a.amount for a in auth.programs if a.approved is not None and a.year == t) + new
            exact("buybacks_plan", (x["program_assumed"], x["offset_assumed"]), (program, offset))
            exact("buybacks_plan", (x["program_known"], x["offset_known"]), floors)
            equal("buybacks_plan", x["program"] + x["program_cut"], max(program, floors[0]))
            exact("buybacks_plan", x["offset"], max(offset, floors[1]))
            equal("buybacks_plan", x["program_implied"], x["program"] - floors[0])
            equal("buybacks_plan", x["offset_implied"], x["offset"] - floors[1])
            equal("buybacks_plan", -c["buybacks"], x["program"] + x["offset"])
            equal("authorization", x["authorization_added"], added)
            equal("authorization", x["budget_open"], budget + added)
            equal("authorization", x["budget_close"], x["budget_open"] - x["program"])
            equal("authorization", x["budget_close"], sum(v for k, v in x.items() if "remaining" in k and v == v))
            at_most("authorization", x["program"], x["budget_open"])
            at_most("authorization", -x["program_cut"], 0.0, 0.0)
            at_most("authorization", min(x["program_cut"], x["budget_close"]), 0.0)  # cut only when it is used up
            budget = x["budget_close"]
    return found, worst


def assert_invariants(m, schedule: DebtSchedule, values: dict, auth=None) -> dict[str, float]:
    """The engine's own checks pass and no recomputed invariant is broken. Returns the largest residual of
    each recomputed sum."""
    assert (m.checks.status == "pass").all(), m.checks[m.checks.status != "pass"].to_string()
    found, worst = measure(m, schedule, values, auth)
    assert not found, found[:5]
    return worst
