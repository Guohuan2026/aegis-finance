"""The draft stress demo (M3 increment 10, slice 10d; D-116, D-121).

The verified base run beside the downside and the four one-factor stresses, as `aegis liquidity headroom` logged
them: each measure, where it falls, and each scenario's change from the base. Every figure is a typed reference
(`core.Fig`). Two things are kept apart (Codex ZZ4): a set that fails the D-006 benchmark is review evidence,
unvalidated, which says nothing about cash; a funding gap or a covenant breach inside a run is a modelled shortfall.
The prose is Claude's, for Guohuan's review. It is a draft: not a forecast, not a compliance conclusion.
"""

from __future__ import annotations

from aegis.deliver.core import Fig

HDR = "liquidity headroom"
SCENARIOS = ("base", "downside", "stress_revenue", "stress_margin", "stress_rates", "stress_inventory")
NAMES = {"base": "Base", "downside": "Downside", "stress_revenue": "Revenue", "stress_margin": "Margin",
         "stress_rates": "Rates", "stress_inventory": "Inventory"}  # fmt: skip
SHORT = {"base": "b", "downside": "d", "stress_revenue": "rv", "stress_margin": "mg", "stress_rates": "rt",
         "stress_inventory": "iv"}  # fmt: skip
MEASURES = (  # key, row label, unit (a ratio or $m)
    ("min_liquidity_annual", "Minimum liquidity, year ends, $m", "$m"),
    ("min_liquidity_quarterly", "Minimum liquidity, quarterly checkpoints, $m", "$m"),
    ("first_gap", "First funding gap, $m", "$m"),
    ("largest_gap", "Largest funding gap, $m", "$m"),
    ("peak_draw", "Peak revolver draw, $m", "$m"),
    ("refinancing_need", "Refinancing need, $m", "$m"),
    ("tightest_covenant", "Tightest covenant window", "x"),
    ("lowest_dscr", "Lowest DSCR, gross", "x"),
    ("highest_leverage", "Highest debt / EBITDA", "x"),
)
WHERE = ("first_gap", "largest_gap", "peak_draw", "tightest_covenant")
PERIOD = "the run's forecast, quarterly allocation"
KEY = {"min_liquidity_annual": "liq", "min_liquidity_quarterly": "liqq", "first_gap": "gap", "largest_gap": "big",
       "peak_draw": "peak", "refinancing_need": "refi", "tightest_covenant": "cov", "lowest_dscr": "dscr",
       "highest_leverage": "lev"}  # fmt: skip


def _col(s: str) -> tuple[str, ...]:
    return ("columns", {"scenario": s})


def _figs() -> tuple[Fig, ...]:
    figs = []
    for s in SCENARIOS:
        p = SHORT[s]
        figs += [Fig(f"{p}_validation", HDR, (*_col(s), "validation"), "text", "D-006 benchmark", s),
                 Fig(f"{p}_checks", HDR, (*_col(s), "passed"), "flag", "the schedule's own checks", s),
                 Fig(f"{p}_run", HDR, (*_col(s), "run_id"), "text", "the kept run", s)]  # fmt: skip
        for key, _, unit in MEASURES:
            m = (*_col(s), "measures", {"key": key})
            figs.append(Fig(f"{p}_{KEY[key]}", HDR, (*m, "value"), unit, PERIOD, s, 2 if unit == "x" else 1,
                            missing="none"))  # fmt: skip
            if key in WHERE:
                figs.append(Fig(f"{p}_{KEY[key]}_at", HDR, (*m, "at"), "text", PERIOD, s, missing="none"))
            if s != "base":
                figs.append(Fig(f"{p}_{KEY[key]}_chg", HDR, ("changes", {"scenario": s, "key": key}, "change"),
                                f"{unit} change", "change from the base", s, 2 if unit == "x" else 1,
                                missing="by date" if key == "first_gap" else "n.a."))  # fmt: skip
    return tuple(figs)


FIGS: tuple[Fig, ...] = (Fig("basis", HDR, ("columns", {"scenario": "base"}, "basis"), "text", "the base run"),
                         *_figs())  # fmt: skip


def _row(cells: str) -> str:
    return "| " + cells + " |"


def _table(suffix: str, scenarios: tuple[str, ...]) -> str:
    head = _row("Measure | " + " | ".join(NAMES[s] for s in scenarios)) + "\n" + _row(
        " | ".join("---" for _ in range(len(scenarios) + 1)))  # fmt: skip
    rows = [_row(f"{label} | " + " | ".join(f"{{{{{SHORT[s]}_{KEY[key]}{suffix}}}}}" for s in scenarios))
            for key, label, _ in MEASURES]  # fmt: skip
    return head + "\n" + "\n".join(rows)


_STATUS_ROWS = [
    _row(f"{NAMES[s]} | {{{{{SHORT[s]}_validation}}}} | {{{{{SHORT[s]}_checks}}}} | {{{{{SHORT[s]}_run}}}}")
    for s in SCENARIOS
]
_STATUS = "\n".join(
    [
        _row("Scenario | D-006 validation | Schedule checks pass | Kept run"),
        _row("--- | --- | --- | ---"),
        *_STATUS_ROWS,
    ]
)
_WHERE_ROWS = [_row(f"{NAMES[s]} | " + " | ".join(f"{{{{{SHORT[s]}_{KEY[k]}_at}}}}" for k in WHERE)) for s in SCENARIOS]
_WHERE = "\n".join(
    [
        _row("Scenario | First funding gap | Largest funding gap | Peak revolver draw | Tightest covenant window"),
        _row("--- | --- | --- | --- | ---"),
        *_WHERE_ROWS,
    ]
)

TEMPLATE = (
    """\
# DRAFT: stress demo, The Hershey Company

**Draft for Guohuan's review, written by Claude from logged model results (D-116).** Modelled estimates: not a
forecast, not a compliance conclusion, not investment advice. Every figure is read from the run log and listed
under Sources. The base is the {{basis}}.

## What is shown

The verified base run beside the downside (D-081) and the four one-factor stresses (revenue, margin, rates,
inventory; sizes in D-084), each run through the same liquidity, covenant, cash-flow and leverage tools (D-083,
D-085). The macro scenario run is not kept (D-086), so it is not shown.

## Two different failures

- **Unvalidated:** a set whose D-006 validation is "failed" misses the benchmark on amounts. Its run is review
  evidence, never a validated forecast (D-061, Codex YY). This says nothing about cash.
- **Shortfall:** a funding gap, a negative liquidity or a covenant window below its minimum inside a run is a
  modelled shortfall of that run. The schedule checks say whether the run's own quarterly bridges hold.

"""
    + _STATUS
    + """

## The measures

"""
    + _table("", SCENARIOS)
    + """

## Change from the base

Each scenario less the base. A missing gap or need counts as zero; the first gap is compared by its date instead,
since an earlier, smaller gap is worse (D-083).

"""
    + _table("_chg", SCENARIOS[1:])
    + """

## Where each falls

"""
    + _WHERE
    + """

## Reading it

- Liquidity is cash plus undrawn committed revolver capacity. Every run, the base included, assumes the revolver is
  not renewed, so a gap at its expiry is a refinancing date to plan for, not a forecast of default.
- DSCR is gross, before refinancing. A year in which the revolver expires and is repaid into negative cash shows
  lower debt, so read leverage beside the funding gap.
- Only the base is validated. The other columns show how the tools respond to a shock, on sets that fail D-006 and
  stay unvalidated (D-006, D-084).

*Draft. Modelled estimates only. Not investment advice.*
"""
)
