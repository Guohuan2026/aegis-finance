"""The DCF to enterprise value (M3 increment 6, slice 6c; D-091 QQ2 A and QQ5 A, D-095).

Valuation date: the latest verified balance sheet, the quarterly schedule's snapshot (2026-09-27 for Hershey), so the
bridge (6d) uses that balance sheet. Cash flows, each discounted at WACC (§21.2) to its middle (mid-year convention):

- the stub to the fiscal year end, from the quarterly allocation (§18.2): operating cash before interest, less the tax
  saved by its interest (interest x t), plus capex; t is the fiscal year's effective rate (§21.1);
- each later forecast year's FCFF (§21.1), at stub + k - 0.5 years;
- the terminal value at the end of the last forecast year, by Gordon growth on the following year's FCFF:
  NOPAT x (1 + g) x (1 - g / RONIC), so growth is paid for by reinvestment at the stated return on new capital, divided
  by WACC - g; g may not exceed the cap (DGS10 at the cutoff, the nominal-growth ceiling) nor reach WACC or RONIC.

The exit-multiple cross-check is the multiple the terminal value implies on the last year's EBITDA, shown beside the
terminal value's share of the enterprise value. Years are counted in days / 365.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from aegis.valuation import fcff as valuation_fcff

DAYS = 365.0
TERMINAL_GROWTH = 0.025  # Claude's judgment under Guohuan's standing instruction (D-095)
RONIC = 0.12  # Claude's judgment under Guohuan's standing instruction (D-095)


@dataclass(frozen=True)
class Flow:
    label: str
    cash_flow: float
    years: float  # from the valuation date to the discounting point
    factor: float
    present_value: float


@dataclass(frozen=True)
class Dcf:
    valuation_date: date
    wacc: float
    growth: float
    ronic: float
    flows: tuple[Flow, ...]  # the stub and each forecast year
    terminal_cash_flow: float  # the year after the forecast
    terminal_value: float  # at the end of the last forecast year
    terminal_present_value: float
    enterprise_value: float
    implied_ebitda_multiple: float  # terminal value / the last year's EBITDA
    terminal_share: float  # of the enterprise value


def stub_cash_flow(flows: dict[str, float], interest: float, tax_rate: float) -> float:
    """The stub's FCFF from the quarterly allocation: CFO before interest - interest x t + capex."""
    return flows["cfo_before_interest"] - interest * tax_rate + flows["capex"]


def value(valuation_date: date, stub_end: date, stub_flow: float, years: tuple[valuation_fcff.Year, ...],
          wacc: float, growth: float, ronic: float, cap: float) -> Dcf:  # fmt: skip
    """Enterprise value at the valuation date. `years` are the forecast years after the stub, in order."""
    if not years:
        raise ValueError("no forecast years after the stub")
    if ronic <= 0:
        raise ValueError(f"RONIC {ronic:.2%} must be positive")
    if growth > cap:
        raise ValueError(f"terminal growth {growth:.2%} exceeds the cap {cap:.2%} (DGS10 at the cutoff)")
    if growth >= wacc or growth >= ronic:
        raise ValueError(f"terminal growth {growth:.2%} must stay below WACC {wacc:.2%} and RONIC {ronic:.2%}")
    stub = (stub_end - valuation_date).days / DAYS
    if not 0 <= stub < 1:
        raise ValueError(f"the stub from {valuation_date} to {stub_end} is not within one year")
    flows = []

    def flow(label: str, cash: float, t: float) -> None:
        f = (1 + wacc) ** -t
        flows.append(Flow(label, cash, t, f, cash * f))

    flow(f"stub {valuation_date} to {stub_end}", stub_flow, stub / 2)
    for k, y in enumerate(years, 1):
        flow(f"FY{y.fiscal_year}", y.fcff, stub + k - 0.5)
    last = years[-1]
    terminal_flow = last.nopat * (1 + growth) * (1 - growth / ronic)
    tv = terminal_flow / (wacc - growth)
    tv_pv = tv * (1 + wacc) ** -(stub + len(years))
    ev = sum(f.present_value for f in flows) + tv_pv
    ebitda = last.ebit + last.depreciation + last.amortization
    return Dcf(valuation_date, wacc, growth, ronic, tuple(flows), terminal_flow, tv, tv_pv, ev, tv / ebitda, tv_pv / ev)
