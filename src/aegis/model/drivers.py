"""Historical driver ratios and the mechanical assumption set (M2).

`driver_history` computes each driver for every historical year from the standardized statements.
`mechanical_set` turns them into a complete assumption set: three-year averages where a historical basis
exists, and `judgment:pending` placeholders where none does. It is a test and inspection tool, labelled
"mechanical, not a base case, not approved (H5)": it is never a forecast anyone has judged (decision
J8, provisional).

Every forecast year, the first included, is projected from the last 10-K: the label says "annual-only
forecast", and 10-Q results are not used (J2, D-039).

Amortization (decision J4, D-034): standardized D&A is one total that includes the amortization of
intangibles. Given the cited amortization (`aegis.model.amortization`), the historical depreciation rate
is (D&A - amortization) / opening net PP&E, and the mechanical set takes the 10-K's estimate for each
forecast year, with basis `guidance:<that 10-K's accession>` (J10, D-039). Without it (the interim of
increment 1, allowed only in this labelled mechanical set), the rate is total D&A / opening net PP&E and
amortization is a zero placeholder.

Growth (R22, D-035; J11, D-039): given the perimeter bridge (`aegis.model.organic`), the history gains
`revenue_growth_ex_ma` (defined only where the bridge settles the M&A effect) and the mechanical
growth is a labelled mixed-basis average, `revenue_growth_mixed`: growth without the disclosed net M&A
effect where one is disclosed, reported growth where nothing touches revenue or the effect is not
disclosed. The rationale names the basis of each year.

Repurchases (K4, L5; D-042; N6, D-043): given the cited bridge (`aegis.model.authorization`),
`buybacks_program` and `buybacks_offset` are its program and offset columns. Each mechanical year's two
must add up to the standardized repurchases within the rows' printed rounding, or the set is refused; the
rounding residual is left out of the forecast. Without the bridge all repurchases count as program
purchases and the offset is zero.

Operating items (J7, D-040): restructuring is its own driver, cash in the same year. Impairments must
name an asset line, so history cannot attribute them: they are zero placeholders. `other_operating` is
what remains between SG&A and operating income.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pandas as pd

from aegis.model import assumptions as asm
from aegis.model.amortization import ESTIMATE, Amortization
from aegis.model.history import History
from aegis.model.organic import ADJUSTABLE, OrganicGrowth

if TYPE_CHECKING:
    from aegis.model.authorization import Authorization

DAYS = 365.0
MECHANICAL_LABEL = ("mechanical (3-year historical averages), annual-only forecast, not a base case, not approved "
                    "(H5)")  # fmt: skip
MECHANICAL_LABEL_CITED = ("mechanical (3-year historical averages and the 10-K's amortization estimate), annual-only "
                          "forecast, not a base case, not approved (H5)")  # fmt: skip
MECHANICAL_YEARS = 3
GROWTH_TERMS = {  # bridge status -> how the mixed-basis average uses that year
    "no_event": "reported, no perimeter event",
    "no_revenue_perimeter_change": "reported, no revenue perimeter change",
    "not_disclosed": "reported, adjusted growth unavailable: an acquisition touches it and the effect is not "
    "disclosed (L46)",
}  # fmt: skip


def _ratio(num: float | None, den: float | None) -> float | None:
    if num is None or den is None or den == 0:
        return None
    return num / den


def _neg(x: float | None) -> float | None:
    return None if x is None else -x


def _drivers(
    h: History,
    amortization: Amortization | None = None,
    organic: OrganicGrowth | None = None,
    repurchases: Authorization | None = None,
) -> dict[str, Callable[[int], float | None]]:
    v = h.value

    def total_buybacks(y: int) -> float | None:
        return _neg(v("buybacks", y, 0.0))

    def program_buybacks(y: int) -> float | None:
        return total_buybacks(y) if repurchases is None else repurchases.program_history.get(y)

    def offset_buybacks(y: int) -> float | None:
        return 0.0 if repurchases is None else repurchases.offset_history.get(y)

    def prior(line: str, y: int) -> float | None:
        return v(line, y - 1)

    def growth(y: int) -> float | None:
        ratio = _ratio(v("revenue", y), prior("revenue", y))
        return None if ratio is None else ratio - 1

    def organic_growth(y: int) -> float | None:
        if growth(y) is None or organic.status.get(y) not in ADJUSTABLE or y not in organic.adjustment:
            return None  # not disclosed, under review, or no bridge row: unavailable (J11)
        return growth(y) - organic.adjustment[y]

    def mixed_growth(y: int) -> float | None:
        return growth(y) if organic.status.get(y) == "not_disclosed" else organic_growth(y)

    def other_operating(y: int) -> float | None:
        if None in (v("operating_income", y), v("gross_profit", y), v("sga", y)):
            return None
        between = v("operating_income", y) - v("gross_profit", y) - v("sga", y)
        return between - v("restructuring_costs", y, 0.0) - v("impairment_charges", y, 0.0)

    def depreciation(y: int) -> float | None:
        if amortization is None:
            return v("d_and_a", y)  # interim: total D&A
        if v("d_and_a", y) is None or y not in amortization.expense:
            return None
        return v("d_and_a", y) - amortization.expense[y]

    cited = {} if amortization is None else {"amortization": lambda y: amortization.expense.get(y)}
    if organic is not None:
        cited["revenue_growth_ex_ma"] = organic_growth
        cited["revenue_growth_mixed"] = mixed_growth
    return cited | {
        "revenue_growth": growth,
        "gross_margin": lambda y: _ratio(v("gross_profit", y), v("revenue", y)),
        "sga_pct_revenue": lambda y: _ratio(_neg(v("sga", y)), v("revenue", y)),
        "restructuring": lambda y: None if v("operating_income", y) is None else v("restructuring_costs", y, 0.0),
        "other_operating": other_operating,
        "other_nonoperating": lambda y: v("other_nonoperating", y, 0.0) if v("pretax_income", y) is not None else None,
        "tax_rate": lambda y: _ratio(_neg(v("income_tax", y)), v("pretax_income", y))
        if (v("pretax_income", y) or 0) > 0 else None,
        "dso_days": lambda y: None if _ratio(v("accounts_receivable", y), v("revenue", y)) is None
        else DAYS * v("accounts_receivable", y) / v("revenue", y),
        "dio_days": lambda y: None if _ratio(v("inventory", y), _neg(v("cogs", y))) is None
        else DAYS * v("inventory", y) / -v("cogs", y),
        "dpo_days": lambda y: None if _ratio(v("accounts_payable", y), _neg(v("cogs", y))) is None
        else DAYS * v("accounts_payable", y) / -v("cogs", y),
        "prepaid_pct_revenue": lambda y: _ratio(v("prepaid_other_current", y, 0.0), v("revenue", y)),
        "accrued_pct_revenue": lambda y: _ratio(v("accrued_liabilities", y, 0.0), v("revenue", y)),
        "capex_pct_revenue": lambda y: _ratio(_neg(v("capex", y)), v("revenue", y)),
        "depreciation_rate": lambda y: _ratio(depreciation(y), prior("ppe_net", y)),
        "stock_comp_pct_revenue": lambda y: _ratio(v("stock_comp", y, 0.0), v("revenue", y)),
        "dividend_growth": lambda y: None if _ratio(v("dividends", y), prior("dividends", y)) is None
        else v("dividends", y) / prior("dividends", y) - 1,
        "buybacks": total_buybacks,
        "buybacks_program": program_buybacks,
        "buybacks_offset": offset_buybacks,
        "min_cash": lambda y: v("cash", y),
        "implied_interest_rate": lambda y: _ratio(_neg(v("interest_net", y)), prior("total_debt", y)),
    }  # fmt: skip


def driver_history(
    h: History,
    amortization: Amortization | None = None,
    organic: OrganicGrowth | None = None,
    repurchases: Authorization | None = None,
) -> dict[str, dict[int, float | None]]:
    """Driver -> fiscal year -> value (None where undefined, e.g. no prior year or a pre-tax loss)."""
    drivers = _drivers(h, amortization, organic, repurchases)
    return {name: {y: fn(y) for y in h.years} for name, fn in drivers.items()}


def driver_table(
    h: History,
    amortization: Amortization | None = None,
    organic: OrganicGrowth | None = None,
    repurchases: Authorization | None = None,
) -> pd.DataFrame:
    """The same as a table: one row per driver, one column per fiscal year."""
    return pd.DataFrame(driver_history(h, amortization, organic, repurchases)).T.reindex(columns=list(h.years))


def _organic_rationale(organic: OrganicGrowth, years: list[int]) -> str:
    parts = []
    for y in years:
        status = organic.status.get(y)
        if status == "disclosed":
            about = "approximately " if organic.approximate.get(y) else ""
            pp = organic.adjustment[y] * 100
            parts.append(f"FY{y} excluding {about}{pp:g} pp of disclosed net M&A ({organic.source[y]})")
        else:
            parts.append(f"FY{y} {GROWTH_TERMS.get(status, f'undefined ({status})')}")
    return f"mixed-basis growth average of FY{years[0]}-FY{years[-1]} net sales (J11): " + "; ".join(parts)


# Mechanical set: the historical driver behind each key, or a placeholder with its reason.
MECHANICAL_SOURCE = {
    "valve_rate": "implied_interest_rate",
    "cp_rate": "implied_interest_rate",  # one labelled proxy for every short-term tier (L1, D-042)
    "bank_rate": "implied_interest_rate",
    "refinance_coupon": "implied_interest_rate",
}
NAMED_ASSET = "an impairment must name its asset line, which history does not; none is assumed (J7, D-040)"
PLACEHOLDERS = {  # key: (value, reason)
    "amortization": (0.0, "no filed amortization estimate supplied (J4 interim, mechanical runs only)"),
    "cash_rate": (0.0, "interest income is not standardized separately; interest_net is net"),
    "refinance_share": (1.0, "no historical basis; every maturing note is assumed re-issued"),
    "refinance_tenor_years": (10.0, "no historical basis"),
    "loss_tax_benefit_rate": (0.0, "no tax benefit in a loss year unless an assumption supports a same-year cash "
                              "benefit (J7, D-039)"),
    "revolver_refinance_share": (0.0, "no refinancing of revolver draws is assumed: they are repaid at the "
                                 "revolver's expiry (J9, D-042)"),
    "cp_rollover_after_expiry": (0.0, "no commercial paper is rolled over once the revolver no longer backstops it "
                                 "(J9, D-042)"),
    "bank_rollover_share": (0.0, "no rollover of bank borrowings is assumed: the lines have no disclosed term or "
                            "commitment, so renewal has no basis (J9, D-042)"),
    "buyback_new_authorization": (0.0, "no future repurchase authorization is assumed (L5, D-042)"),
    "impairment_goodwill": (0.0, NAMED_ASSET),
    "impairment_intangibles": (0.0, NAMED_ASSET),
    "impairment_ppe": (0.0, NAMED_ASSET),
}  # fmt: skip


def _reconcile_split(h: History, history: dict, repurchases: Authorization) -> str:
    """N6 (D-043): each mechanical year's cited program and offset purchases must add up to the
    standardized repurchases within the two rows' printed rounding. Returns the means' reconciliation for
    the rationale; the residual is left out of the forecast."""
    years = list(h.years[-MECHANICAL_YEARS:])
    for y in years:
        p, o, total = history["buybacks_program"][y], history["buybacks_offset"][y], history["buybacks"][y]
        if p is None or o is None or total is None:
            continue  # the missing year is refused with the other undefined drivers
        tol = repurchases.history_tolerance[y]
        if abs(p + o - total) > tol + 1e-9:
            raise ValueError(f"FY{y}: cited program {p:,.1f} and offset {o:,.1f} $m do not add up to the "
                             f"standardized repurchases {total:,.3f} $m within the printed rounding ({tol:,.1f} $m; "
                             "N6)")  # fmt: skip
    keys = ("buybacks_program", "buybacks_offset", "buybacks")
    if any(history[k][y] is None for k in keys for y in years):
        return ""
    mean = {k: sum(history[k][y] for y in years) / len(years) for k in keys}
    residual = mean["buybacks"] - mean["buybacks_program"] - mean["buybacks_offset"]
    tol = sum(repurchases.history_tolerance[y] for y in years) / len(years)
    return (
        f"with the program mean they reconcile with the standardized repurchases' mean of {mean['buybacks']:,.3f} "
        f"within {residual:+.4f} $m (printed rounding {tol:,.1f} $m), a residual left out of the forecast (N6)"
    )


def mechanical_set(
    h: History,
    horizon_years: int = 5,
    amortization: Amortization | None = None,
    organic: OrganicGrowth | None = None,
    repurchases: Authorization | None = None,
) -> asm.AssumptionSet:
    """A complete draft set from filings alone: 3-year averages (revenue growth without the disclosed
    acquisition effects, if given; repurchases split into the cited program and offset purchases, if
    given), the 10-K's amortization estimate if given, and labelled placeholders."""
    history = driver_history(h, amortization, organic, repurchases)
    split = None if repurchases is None else _reconcile_split(h, history, repurchases)
    items = {}
    for key in asm.KEYS:
        if key == "amortization" and amortization is not None:
            if horizon_years > len(amortization.estimate):
                raise ValueError(f"amortization: the estimate in {amortization.source} covers "
                                 f"{len(amortization.estimate)} years, not {horizon_years}; a longer horizon "
                                 "needs an assumption file")  # fmt: skip
            buckets = ", ".join(f"FY{h.base_year + t} {concept}" for t, concept in
                                enumerate(ESTIMATE[:horizon_years], start=1))  # fmt: skip
            items[key] = {
                "values": list(amortization.estimate[:horizon_years]),
                "basis": f"guidance:{amortization.source}",
                "source_ref": f"{amortization.source} us-gaap facts at the FY{h.base_year} year end: {buckets}",
                "rationale": "the 10-K's estimated amortization expense for each of the next five years",
            }
            continue
        if key in PLACEHOLDERS:
            value, reason = PLACEHOLDERS[key]
            items[key] = {"values": value, "basis": asm.PENDING, "rationale": reason}
            continue
        driver = MECHANICAL_SOURCE.get(key, key)
        if key == "revenue_growth" and organic is not None:
            driver = "revenue_growth_mixed"
        years = list(h.years[-MECHANICAL_YEARS:])
        if len(years) < MECHANICAL_YEARS or any(history[driver][y] is None for y in years):
            raise ValueError(f"{driver}: needs {MECHANICAL_YEARS} defined years ending FY{h.base_year}, has "
                             f"{ {y: history[driver][y] for y in years} }")  # fmt: skip
        mean = sum(history[driver][y] for y in years) / MECHANICAL_YEARS
        basis = f"hist_avg_{MECHANICAL_YEARS}y" + (f":{driver}" if driver != key else "")
        rationale = f"mean of FY{years[0]}-FY{years[-1]}"
        if driver == "revenue_growth_mixed":
            rationale = _organic_rationale(organic, years)
        elif key in ("cp_rate", "bank_rate"):
            rationale += "; a labelled proxy: the revolver's rate, not a rate for this tier (L54, D-042)"
        elif key == "buybacks_program":
            rationale += (f" program purchases cited from {repurchases.history_source} (L5)" if split else
                          ": no cited split, so every repurchase counts as a program purchase")  # fmt: skip
        elif key == "buybacks_offset":
            rationale += (f" offset purchases cited from {repurchases.history_source}, outside any authorization "
                          f"(L5); {split}" if split else ": no cited split")  # fmt: skip
        elif key == "restructuring":
            rationale += ", paid in cash in the same year (J7, D-040)"
        items[key] = {"values": mean, "basis": basis, "rationale": rationale}
    label = MECHANICAL_LABEL if amortization is None else MECHANICAL_LABEL_CITED
    return asm.build(cik=h.cik, scenario="mechanical", as_of=h.as_of, horizon_years=horizon_years, items=items,
                     status="draft", label=label)  # fmt: skip
