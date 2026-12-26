"""Free cash flow to the firm from a verified run (M3 increment 6, slice 6a; D-091, QQ3 A).

FCFF = EBIT x (1 - t) + depreciation + amortization + impairments - capex + the change in operating working capital
(the run's cash-flow sign: a build is negative). EBIT is the run's operating income; t is the run's effective tax rate
that year, income tax / pre-tax income (the tax-rate driver when pre-tax income is positive); a year with pre-tax
income at or below zero is refused, since the loss rules then decide tax (§16). Operating leases stay operating, so
lease cost stays in EBIT and no lease liability enters the bridge (as GAAP EBITDA, §15). Stock-based compensation is
a cost (not added back). Non-operating items (`other_nonoperating`, interest) are outside FCFF; the bridge (6d)
treats their balances. FCFF is a cash flow, not a value: it is shown without the valuation gate (D-090).
"""

from __future__ import annotations

from dataclasses import dataclass

from aegis.credit.metrics import RunBundle

WORKING_CAPITAL = ("change_receivables", "change_inventory", "change_prepaid", "change_payables", "change_accrued")
IMPAIRMENTS = ("impairment_goodwill", "impairment_intangibles", "impairment_ppe")


@dataclass(frozen=True)
class Year:
    fiscal_year: int
    ebit: float
    tax_rate: float
    nopat: float
    depreciation: float
    amortization: float
    impairments: float
    capex: float  # negative: cash out
    working_capital: float  # the change, cash-flow sign
    fcff: float


def years(b: RunBundle) -> tuple[Year, ...]:
    f = b.forecast
    out = []
    for y in b.years():
        pretax, tax = f[("IS", "pretax_income", y)], -f[("IS", "income_tax", y)]
        if pretax <= 0:
            raise ValueError(
                f"FY{y}: pre-tax income {pretax:,.1f} is not positive; the effective tax rate is undefined"
            )
        t = tax / pretax
        ebit = f[("IS", "operating_income", y)]
        dep, amort = f[("CF", "depreciation", y)], f[("CF", "amortization", y)]
        imp = sum(f[("CF", k, y)] for k in IMPAIRMENTS)
        capex = f[("CF", "capex", y)]
        wc = sum(f[("CF", k, y)] for k in WORKING_CAPITAL)
        nopat = ebit * (1 - t)
        out.append(Year(y, ebit, t, nopat, dep, amort, imp, capex, wc, nopat + dep + amort + imp + capex + wc))
    return tuple(out)
