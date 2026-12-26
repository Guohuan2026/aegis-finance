"""One-driver sensitivity of a projection (M2 increment 4, its mechanical part; D-037).

Each row adds one fixed step to one driver in every forecast year (a sustained shock, labelled as such;
J13, D-039), re-projects with everything else unchanged, and reports a few outputs beside the unshocked
set's. A moved set is a draft: the moved driver's basis becomes `judgment:pending` (nobody has judged
the new value), and its source_ref keeps the original basis and the step. The table is a tool for
scenario work, which needs Guohuan's approval (H5); its rows are not scenarios.
"""

from __future__ import annotations

import pandas as pd

from aegis.model import assumptions as asm
from aegis.model import benchmark, engine
from aegis.model.history import History
from aegis.model.schedules import DebtSchedule

DEFAULT_SHOCKS: dict[str, tuple[float, ...]] = {  # driver: steps added to every forecast year (0.01 = 1 point)
    "revenue_growth": (-0.02, -0.01, 0.01, 0.02),
    "gross_margin": (-0.02, -0.01, 0.01, 0.02),
    "sga_pct_revenue": (-0.01, 0.01),
    "capex_pct_revenue": (-0.005, 0.005),
    "valve_rate": (-0.01, 0.01),
}
COLUMNS = ["driver", "step", "set_id", "cumulative_net_income", "final_cash", "min_liquidity", "min_headroom",
           "first_funding_gap_year", "first_cash_floor_breach_year", "first_debt_service_shortfall_year",
           "note"]  # fmt: skip
YEARS = (
    "first_funding_gap_year",
    "first_cash_floor_breach_year",
    "first_debt_service_shortfall_year",
)  # "none" if never


def shocked(aset: asm.AssumptionSet, key: str, step: float) -> asm.AssumptionSet:
    """`aset` with `step` added to driver `key` in every forecast year, validated like any set."""
    if key not in {x.key for x in aset.assumptions}:
        raise ValueError(f"unknown driver {key!r}")
    items = {}
    for x in aset.assumptions:
        moved = x.key == key
        items[x.key] = {
            "values": [v + step for v in x.values] if moved else list(x.values),
            "basis": asm.PENDING if moved else x.basis,
            "source_ref": f"sensitivity: {x.basis} {step:+g}" if moved else x.source_ref,
            "rationale": f"set {aset.set_id[:12]} with {key} moved by {step:+g} in every forecast year (sustained)"
            if moved else x.rationale,
        }  # fmt: skip
    return asm.build(cik=aset.cik, scenario=f"{aset.scenario}, {key} {step:+g} sustained", as_of=aset.as_of,
                     horizon_years=aset.horizon_years, items=items,
                     label=f"sensitivity of set {aset.set_id[:12]}: {key} {step:+g} sustained in every forecast "
                     "year; not a scenario")  # fmt: skip


def outputs(m: engine.ModelResult) -> dict[str, float | int | None]:
    """The figures a sensitivity row reports for one projection ($m; the gap year is None if none)."""
    return {
        "cumulative_net_income": float(m.income_statement.loc["net_income"].sum()),
        "final_cash": float(m.balance_sheet.loc["cash", m.years[-1]]),
        **benchmark.conclusions(m),
    }


def _row(key: str, step: float, aset: asm.AssumptionSet, history: History, schedule: DebtSchedule,
         authorization=None) -> dict:  # fmt: skip
    m = engine.project(history, aset, schedule, authorization=authorization)
    failed = int((m.checks.status != "pass").sum())
    found = outputs(m)
    years = {k: "none" if found[k] is None else found[k] for k in YEARS}
    return {"driver": key, "step": step, "set_id": aset.set_id[:12], **found, **years,
            "note": f"{failed} checks fail" if failed else ""}  # fmt: skip


def table(history: History, aset: asm.AssumptionSet, schedule: DebtSchedule,
          shocks: dict[str, tuple[float, ...]] | None = None, authorization=None) -> pd.DataFrame:  # fmt: skip
    """The unshocked row first, then one row per (driver, step). A step that takes a driver outside its
    allowed range, or that the engine cannot project, is reported in `note`, never clipped."""
    rows = [_row("(none)", 0.0, aset, history, schedule, authorization)]
    for key, steps in (DEFAULT_SHOCKS if shocks is None else shocks).items():
        for step in steps:
            try:
                rows.append(_row(key, step, shocked(aset, key, step), history, schedule, authorization))
            except ValueError as exc:
                rows.append({"driver": key, "step": step, "note": str(exc)})
    return pd.DataFrame(rows, columns=COLUMNS)
