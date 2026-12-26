"""The reverse DCF: the sustained driver shift that makes the model's value equal the dated close (M3 increment 7,
slice 7c; D-098, D-101).

One driver at a time, revenue growth or gross margin, moves by the same x in every forecast year (TT2 A; as the 6e
grids), the other drivers at the frozen base. Each trial re-projects the model and reruns the stub, FCFF, the DCF at
the base WACC, g and RONIC, and the bridge (slices 6c to 6e). The value per share at the valuation date is rolled to
the price date at the cost of equity, less each cited dividend per Common share that went ex in between, itself
carried to the price date (Codex TT4 amend, D-115), and compared with the close; `solver.solve` finds every x in
-10 to +10 points where they are equal (TT3, D-100, D-115). A shifted set is a draft (`judgment:pending`):
never saved or frozen.

The answer is what the model would need to match the price, under every other recorded judgment; it is not a
forecast, a target or a view on the market.
"""

from __future__ import annotations

import csv
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from aegis.valuation import dcf, grids, solver
from aegis.valuation.price import Price

DRIVERS = {"revenue-growth": grids.REVENUE, "gross-margin": grids.MARGIN}
DIVIDENDS = Path("data/curated/dividends.csv")
DIVIDEND_FIELDS = ("cik", "share_class", "ex_date", "amount", "currency", "source", "source_date", "citation", "author",
                   "approved_by")  # fmt: skip


@dataclass(frozen=True)
class Dividend:
    ex_date: date
    amount: float  # per Common share, in the price's currency
    source: str
    source_date: date  # when the source was public


def read_dividends(cik: int, price: Price, path: str | Path = DIVIDENDS) -> tuple[Dividend, ...]:
    """Cited dividends per listed Common share that went ex on or before the price date (TT4 amend, D-115). A row the
    roll would use must come from a source public by its ex date, so by the price date and the cutoff (point in
    time); other share classes are not the priced share."""
    path = Path(path)
    out: dict[date, Dividend] = {}
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != DIVIDEND_FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(DIVIDEND_FIELDS)}")
        for r in reader:
            if None in r or None in r.values() or any(not (r[f] or "").strip() for f in DIVIDEND_FIELDS):
                raise ValueError(f"{path}: every field is required")
            if int(r["cik"]) != cik or r["share_class"] != price.shares_basis:
                continue
            ex, when, amount = (
                date.fromisoformat(r["ex_date"]),
                date.fromisoformat(r["source_date"]),
                float(r["amount"]),
            )
            if ex > price.price_date:
                continue
            if r["currency"] != price.currency:
                raise ValueError(f"{path}: the dividend of {ex} is in {r['currency']}, the close in {price.currency}")
            if not amount > 0:
                raise ValueError(f"{path}: the dividend of {ex} must be positive")
            if when > ex:
                raise ValueError(f"{path}: the source of the dividend of {ex} is dated {when}, after its ex date")
            if ex in out:
                raise ValueError(f"{path}: two dividends go ex on {ex}")
            out[ex] = Dividend(ex, amount, r["source"], when)
    return tuple(out[k] for k in sorted(out))


@dataclass(frozen=True)
class Reverse:
    driver: str  # the assumption key
    close: float
    price_date: date
    base_value: float  # the unshifted value per share, rolled to the price date
    solution: solver.Solution


def require_price_date(price: Price, valuation_date: date, cutoff: date) -> None:
    """TT4 A: the close must be dated on or after the valuation date and on or before the cutoff."""
    if price.price_date < valuation_date:
        raise ValueError(f"the close is dated {price.price_date}, before the valuation date {valuation_date}")
    if price.price_date > cutoff:
        raise ValueError(f"the close is dated {price.price_date}, after the cutoff {cutoff}")


def between(dividends: tuple[Dividend, ...], valuation_date: date, price_date: date) -> tuple[Dividend, ...]:
    """The dividends that went ex after the valuation date and on or before the price date."""
    return tuple(d for d in dividends if valuation_date < d.ex_date <= price_date)


def rolled(per_share: float, valuation_date: date, price_date: date, cost_of_equity: float,
           dividends: tuple[Dividend, ...] = ()) -> float:  # fmt: skip
    """Value per share at the valuation date carried to the price date at the cost of equity (as the 6d bridge), less
    each dividend that went ex in between carried from its ex date to the price date (TT4 amend, D-115): the value
    then is ex those dividends, as the close is."""

    def carry(d: date) -> float:
        return (1 + cost_of_equity) ** ((price_date - d).days / dcf.DAYS)

    paid = between(dividends, valuation_date, price_date)
    return per_share * carry(valuation_date) - sum(x.amount * carry(x.ex_date) for x in paid)


def shift(aset, driver: str, x: float):
    """The set with `driver` moved by x in every forecast year; x = 0 is the set itself."""
    if driver not in DRIVERS.values():
        raise KeyError(f"unknown driver {driver!r}")
    return grids.shocked_set(aset, x if driver == grids.MARGIN else 0.0, x if driver == grids.REVENUE else 0.0)


def solve(driver: str, price: Price, value_at: Callable[[float], float], low: float = solver.LOW,
          high: float = solver.HIGH, step: float = solver.STEP, tol: float = solver.TOL) -> Reverse:  # fmt: skip
    """`value_at(x)`: value per share at the price date with the driver shifted by x (a ValueError is a refused
    trial, a gap). Solves value_at(x) = close."""
    base = value_at(0.0)
    s = solver.solve(lambda x: value_at(x) - price.close, low, high, step, tol)
    return Reverse(driver, price.close, price.price_date, base, s)


def implied_path(aset, driver: str, x: float) -> tuple[float, ...]:
    """The driver's value in each forecast year after the shift."""
    return next(a.values for a in shift(aset, driver, x).assumptions if a.key == driver)
