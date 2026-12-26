"""Interest-convention benchmark (D-006, VALIDATION §3; D-036 as amended by Codex, D-039 and D-040).

The model charges valve and cash interest on opening balances, with scheduled note movements
time-weighted. D-006 makes an average-balance fixed point the benchmark. The gate is on conclusions,
not on interest expense, and every row is a hard check:
- the benchmark converged and passes its own accounting checks;
- the first year with a funding gap (cash below zero) is the same;
- the first year cash ends below the minimum cash balance is the same;
- the first year with a modelled debt-service shortfall before distributions is the same (J9, L3; D-042);
- minimum liquidity (year-end cash plus undrawn committed capacity; bank lines are not committed) and
  minimum headroom (liquidity above the minimum cash) move by at most one tolerance, fixed before the
  run: TOLERANCE_SHARE of the opening (base-year) revenue (HSY: $5.85m).
If the benchmark cannot be computed, its row fails and the model's own conclusions are still shown, not
compared. Covenant conclusions join in M3, when covenants are modelled.

`bridge` (D-041 answer B, Codex): for each minimum, the year it falls in under each convention and the
difference split into the cash-flow lines that moved, so a failure can be read as an amount change, a
change of year, or both. The parts sum exactly to the difference.
"""

from __future__ import annotations

import pandas as pd

from aegis.model import engine
from aegis.model.assumptions import AssumptionSet
from aegis.model.history import History
from aegis.model.schedules import DebtSchedule

TOLERANCE_SHARE = 0.0005  # of the opening revenue: 0.05% (K1, D-040)
COLUMNS = ["conclusion", "model", "benchmark", "difference", "tolerance", "status"]
TIMINGS = (
    "first_funding_gap_year",
    "first_cash_floor_breach_year",
    "first_debt_service_shortfall_year",
)  # must be identical
AMOUNTS = ("min_liquidity", "min_headroom")  # within one tolerance


def conclusions(m: engine.ModelResult) -> dict[str, float | int | None]:
    """The liquidity conclusions of one projection (a year is None if it never happens)."""
    v, bs = m.valve, m.balance_sheet
    liquidity = {y: v.loc["liquidity", y] for y in m.years}
    below = (
        y
        for y in m.years
        if v.loc["min_cash", y] - bs.loc["cash", y] > engine.tolerance(v.loc["min_cash", y], bs.loc["cash", y])
    )
    short = (y for y in m.years if v.loc["debt_service_shortfall", y] > engine.tolerance(v.loc["debt_due", y]))
    return {
        "first_funding_gap_year": next((y for y in m.years if v.loc["funding_gap", y] > 0), None),
        "first_cash_floor_breach_year": next(below, None),
        "first_debt_service_shortfall_year": next(short, None),
        "min_liquidity": min(liquidity.values()),
        "min_headroom": min(liquidity[y] - v.loc["min_cash", y] for y in m.years),
    }  # fmt: skip


def tolerance(opening_revenue: float) -> float:
    """The one $m tolerance for both amounts, fixed by the opening revenue before the run."""
    return TOLERANCE_SHARE * abs(opening_revenue)


def _year(y: int | None) -> int | str:
    return "none" if y is None else y


def assess(model: dict, benchmark: dict, opening_revenue: float) -> pd.DataFrame:
    """One row per conclusion: does the convention change it?"""
    tol = tolerance(opening_revenue)
    rows = [[k, _year(model[k]), _year(benchmark[k]), None, None, "pass" if model[k] == benchmark[k] else "fail"]
            for k in TIMINGS]  # fmt: skip
    for key in AMOUNTS:
        difference = benchmark[key] - model[key]
        rows.append([key, model[key], benchmark[key], difference, tol, "pass" if abs(difference) <= tol else "fail"])
    return pd.DataFrame(rows, columns=COLUMNS)


BRIDGE_PARTS = ("operating_cash_flow", "investing_cash_flow", "revolver_draws", "revolver_repayments",
                "due_at_expiry_and_bank", "notes_and_distributions", "undrawn_capacity", "year_shift")  # fmt: skip
BRIDGE_COLUMNS = ["conclusion", "model_year", "benchmark_year", "difference", *BRIDGE_PARTS]


def _minimum(m: engine.ModelResult, key: str) -> tuple[int, dict[int, float]]:
    v = m.valve
    value = {y: v.loc["liquidity", y] - (v.loc["min_cash", y] if key == "min_headroom" else 0.0) for y in m.years}
    return min(m.years, key=lambda y: value[y]), value  # the first year if tied


def _cumulative(m: engine.ModelResult, year: int) -> dict[str, float]:
    """Each cash-flow part summed over the forecast years up to `year` (cff split by source)."""
    years = [y for y in m.years if y <= year]
    cf, v = m.cash_flow[years], m.valve[years]
    due = v.loc["due_at_expiry"] + v.loc["bank_due"]
    other = cf.loc["cff"] - v.loc["draw"] + v.loc["repay_revolver"] + due  # notes issued/repaid, dividends, buybacks
    return {"operating_cash_flow": cf.loc["cfo"].sum(), "investing_cash_flow": cf.loc["cfi"].sum(),
            "revolver_draws": v.loc["draw"].sum(), "revolver_repayments": -v.loc["repay_revolver"].sum(),
            "due_at_expiry_and_bank": -due.sum(), "notes_and_distributions": other.sum()}  # fmt: skip


def bridge(model: engine.ModelResult, bench: engine.ModelResult) -> pd.DataFrame:
    """Benchmark minus model for each minimum (AMOUNTS). In the model's minimum year the difference is the
    sum of the moves in each cumulative cash-flow part (the interest and its tax sit in operating cash
    flow) and in undrawn committed capacity; `year_shift` is the benchmark's own move from that year to its
    minimum year. Both runs start from the same opening cash, so the parts add up to the difference."""
    rows = []
    for key in AMOUNTS:
        ym, value_m = _minimum(model, key)
        yb, value_b = _minimum(bench, key)
        cm, cb = _cumulative(model, ym), _cumulative(bench, ym)
        parts = {k: cb[k] - cm[k] for k in cm}
        parts["undrawn_capacity"] = bench.valve.loc["undrawn_committed", ym] - model.valve.loc["undrawn_committed", ym]
        parts["year_shift"] = value_b[yb] - value_b[ym]
        rows.append([key, ym, yb, value_b[yb] - value_m[ym], *(parts[k] for k in BRIDGE_PARTS)])
    return pd.DataFrame(rows, columns=BRIDGE_COLUMNS)


def _benchmark(history: History, aset: AssumptionSet, schedule: DebtSchedule, authorization=None):
    """The average-balance run and the reason it is unusable ("" if usable)."""
    try:
        bench = engine.project(history, aset, schedule, interest_basis="average", authorization=authorization)
    except ValueError as exc:  # the fixed point did not converge
        return None, str(exc)
    failing = int((bench.checks.status != "pass").sum())
    return bench, f"{failing} of its accounting checks fail" if failing else ""


def compare_with_bridge(
    history: History,
    aset: AssumptionSet,
    schedule: DebtSchedule,
    model: engine.ModelResult | None = None,
    authorization=None,
) -> tuple[pd.DataFrame, pd.DataFrame | None]:
    """`compare` and, when the benchmark is usable, its `bridge` (else None)."""
    model = model or engine.project(history, aset, schedule, authorization=authorization)
    bench, problem = _benchmark(history, aset, schedule, authorization)
    table = compare(history, aset, schedule, model, _bench=(bench, problem))
    return table, None if problem else bridge(model, bench)


def compare(history: History, aset: AssumptionSet, schedule: DebtSchedule,
            model: engine.ModelResult | None = None, _bench=None, authorization=None) -> pd.DataFrame:  # fmt: skip
    """Run the benchmark beside the model (re-using `model` if given) and assess the conclusions. If the
    benchmark does not converge or fails its own checks, its row fails and the model's conclusions are
    shown uncompared ("n/a"), so the run can still be diagnosed."""
    model = model or engine.project(history, aset, schedule, authorization=authorization)
    found, revenue = conclusions(model), history.require("revenue", history.base_year)
    bench, problem = _bench or _benchmark(history, aset, schedule, authorization)
    valid = ["benchmark_valid", "", problem or "converged; every check passes", None, None,
             "fail" if problem else "pass"]  # fmt: skip
    if problem:
        rows = [[k, _year(found[k]), None, None, None, "n/a"] for k in TIMINGS]
        rows += [[k, found[k], None, None, tolerance(revenue), "n/a"] for k in AMOUNTS]
        return pd.DataFrame([valid, *rows], columns=COLUMNS)
    return pd.DataFrame([valid, *assess(found, conclusions(bench), revenue).values.tolist()], columns=COLUMNS)
