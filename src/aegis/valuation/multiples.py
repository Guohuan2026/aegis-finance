"""Peer trading multiples at the price date (M3 increment 8, slice 8d; D-102 UU3, D-109).

For each peer that passes the comps QA (D-106, D-108) and has a close typed for exactly the price date (D-003: the
platform never fetches a price), from its comps inputs at that date (`comps_inputs`, last twelve months):

    market value of equity = close x shares outstanding (the cover-page count)
    enterprise value (EV)  = market value + debt + noncontrolling interests - cash
    EV / revenue, EV / EBITDA (EBITDA = GAAP operating income + D&A, no adjustments), P / E = close / diluted EPS

A multiple whose denominator is zero or negative, or whose EV is not positive, is not meaningful: it is shown as
"n/m" and left out of any statistic (L104). No forward multiples (no consensus data, D-102).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from aegis.valuation import price as vpr
from aegis.valuation.comps_inputs import Inputs

MULTIPLES = ("ev_revenue", "ev_ebitda", "pe")
MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class Multiples:
    cik: int
    price_date: date
    close: Decimal
    market_value: Decimal  # $
    ev: Decimal  # $
    ebitda: Decimal  # $
    values: dict[str, Decimal | None]  # None: not meaningful


def _ratio(top: Decimal, bottom: Decimal) -> Decimal | None:
    return top / bottom if top > 0 and bottom > 0 else None


def multiples(r: Inputs, close: Decimal, price_date: date) -> Multiples:
    """The three multiples of one peer; refuses inputs that failed the QA or a close that is not positive."""
    if not r.passed:
        raise ValueError(f"CIK {r.cik} failed the comps QA; it has no multiples (D-106)")
    if close <= 0:
        raise ValueError(f"CIK {r.cik}: the close {close} must be positive")
    v = r.values
    market = close * v["shares"]
    ev = market + v["debt"] + v["nci"] - v["cash"]
    ebitda = v["operating_income"] + v["d_and_a"]
    values = {"ev_revenue": _ratio(ev, v["revenue"]), "ev_ebitda": _ratio(ev, ebitda),
              "pe": _ratio(close, v["diluted_eps"])}  # fmt: skip
    return Multiples(r.cik, price_date, close, market, ev, ebitda, values)


def for_peers(results, prices, as_of: date) -> list[tuple[object, Multiples | None, str, str]]:
    """(peer, multiples or None, why not, who recorded the close) for each peer of `comps_inputs.for_peers`."""
    out: list[tuple[object, Multiples | None, str, str]] = []
    for p, r, why in results:
        if r is None or not r.passed:
            out.append((p, None, "dropped: " + (why or ", ".join(c.name for c in r.checks if not c.passed)), ""))
            continue
        try:
            got = vpr.usable(p.cik, as_of, prices).price
        except ValueError:
            got = None
        if got is None or got.price_date != as_of:
            out.append((p, None, f"no close typed for {as_of}", ""))
            continue
        out.append((p, multiples(r, Decimal(str(got.close)), got.price_date), "", got.recorded_by))
    return out


def multiples_of(s, close: Decimal) -> dict[str, Decimal | None]:
    """The subject's own multiples at its close (a `comps.Subject`); P / E None without its EPS."""
    ev = close * s.shares + s.debt + s.nci - s.cash
    eps = s.diluted_eps
    return {"ev_revenue": _ratio(ev, s.revenue), "ev_ebitda": _ratio(ev, s.ebitda),
            "pe": None if eps is None else _ratio(close, eps)}  # fmt: skip
