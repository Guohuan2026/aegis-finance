"""The monitor's frozen signal rules, risk dimensions and eligibility rule (M4 slice 5a; Codex RRR, SSS; D-156).

Frozen together before any monitor result (RRR5): the seven rules live in ``data/curated/monitor_rules.csv``, whose
SHA-256 is pinned here, so an edited file is refused until a new decision approves it. This module reads and checks
the rules and states the eligibility rule; it evaluates nothing (that is slice 5b).

* A signal is ``fired``, ``cleared`` or ``unavailable``; unavailable never counts as cleared.
* A dimension is assessable when at least one of its signals is fired or cleared.
* An issuer is eligible when at least two dimensions are assessable and one of them is anchored: profitability by
  S2 or funding by S4 (S7 or S5 alone do not anchor). An issuer that is not eligible leaves the G4 count (RRR1);
  the inputs of S2 and S4 are therefore the required ones, every other gap stays unavailable.
* Changes (S1, S6, S7) compare the latest 10-K with the one before, consecutive fiscal years whose ends are 357 to
  371 days apart, each as filed, unavailable on a comparability break.
* Comparability: each change checks only its own inputs (``COMPARE``); S7 needs a positive prior revenue.
* Boundaries as written: ``at_most`` and ``increase_at_least``/``decrease_at_least`` fire on equality, ``below``,
  ``below_either`` and ``need_above_cash`` do not; exact decimal arithmetic on unrounded figures.
* The watchlist rule is frozen here too, and one policy hash covers the file and every constant (SSS1).

A rule-based monitor: not a rating, a recommendation or a probability of default.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

RULES = Path("data/curated/monitor_rules.csv")
APPROVED_POLICY_SHA256 = "073a48dfc5780ace1e2c030051f4911aafe7293460109ae9a5bc980370cabe35"
APPROVED_RULES_SHA256 = "2b9281ab31655677eeb52d5b4fcfedad3e03b2adc0a8d35a63432e2caee30100"
FIELDS = ["signal", "dimension", "anchor", "test", "threshold", "unit", "inputs", "clears_when", "meaning"]
SIGNALS = ("S1", "S2", "S3", "S4", "S5", "S6", "S7")
DIMENSIONS = ("profitability", "leverage", "debt_service", "funding", "working_capital")
ANCHORS = {"S2": "profitability", "S4": "funding"}
TESTS = {"increase_at_least": 1, "decrease_at_least": 1, "at_most": 1, "below": 1, "below_either": 2,
         "need_above_cash": 1}  # fmt: skip
UNITS = ("x", "USD", "days", "fraction")
FIGURES = {  # the slice figures a rule may read (4b-4e)
    "funding": ("ccc", "need_after_dividends", "usable_cash"),
    "rates": ("cover_base", "cover_+300bp"),
    "fx": ("revenue",),
    "leverage": ("ratio", "ebitda", "fcf_less_dividends"),
}
TOOLS = tuple(FIGURES)
YEARS = ("latest", "prior")
CHANGE_TESTS = ("increase_at_least", "decrease_at_least")
MIN_DIMENSIONS = 2
YEAR_GAP_DAYS = (357, 371)  # consecutive fiscal years (52/53-week years included)
# Comparability (SSS4): each change signal checks only its own overlapping 4a inputs, the newer 10-K's prior-year
# comparatives against the older 10-K's own figures; S6 includes the shared year-end balances; S7 needs a positive
# prior revenue. A debt restatement therefore never suppresses S7.
COMPARE = {
    "S1": (
        "operating_income",
        "depreciation_and_amortization",
        "short_term_borrowings",
        "commercial_paper",
        "current_long_term_debt",
        "current_long_term_debt_and_leases",
        "debt_current",
        "long_term_debt_noncurrent",
        "long_term_debt_and_leases_noncurrent",
        "cash",
        "short_term_investments",
    ),
    "S6": ("receivables", "inventory", "payables", "revenue", "cost_of_sales"),
    "S7": ("revenue",),
}
POSITIVE_PRIOR = {"S7": "revenue"}
# The watchlist (RRR3), frozen here with the rules: S2 or S4 fired alone puts an issuer on it, otherwise fired
# signals in at least two distinct dimensions; indeterminate when unavailable signals could change a negative result
WATCH_ALONE = ("S2", "S4")
WATCH_MIN_DIMENSIONS = 2
# Boundaries (SSS5): exact decimal arithmetic on unrounded figures; True = the threshold itself fires
FIRES_AT_EQUALITY = {
    "increase_at_least": True,
    "decrease_at_least": True,
    "at_most": True,
    "below": False,
    "below_either": False,
    "need_above_cash": False,
}
# Bounds (TTT1, TTT2): an input that is only a bound can establish a breach but never clear a signal. The +300bp cover
# is always partial (floating debt outside twelve months is unavailable, D-151); a funding need built on common-only
# dividends or a proxy for debt due is a lower bound; free cash flow less common-only dividends is an upper bound.
FIRE_ONLY = {
    "rates:cover_+300bp": "always",
    "funding:need_after_dividends": "when it or debt due is a proxy",
    "leverage:fcf_less_dividends": "when a proxy",
}
FIRED, CLEARED, UNAVAILABLE = "fired", "cleared", "unavailable"
LABEL = "rule-based monitor: not a rating, a recommendation or a probability of default"


@dataclass(frozen=True)
class Input:
    tool: str
    figure: str
    year: str


@dataclass(frozen=True)
class Rule:
    signal: str
    dimension: str
    anchor: bool
    test: str
    thresholds: tuple[Decimal, ...]
    unit: str
    inputs: tuple[Input, ...]
    clears_when: str
    meaning: str


def rules_sha256(path: Path = RULES) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def policy(path: Path = RULES) -> dict:
    """Everything the monitor is frozen on (SSS1): the rules file's hash and every constant of eligibility,
    comparability, boundaries and the watchlist."""
    return {"rules_sha256": rules_sha256(path), "signals": list(SIGNALS), "dimensions": list(DIMENSIONS),
            "anchors": ANCHORS, "min_dimensions": MIN_DIMENSIONS, "year_gap_days": list(YEAR_GAP_DAYS),
            "compare": {k: list(v) for k, v in COMPARE.items()}, "positive_prior": POSITIVE_PRIOR,
            "fires_at_equality": FIRES_AT_EQUALITY, "watch_alone": list(WATCH_ALONE),
            "watch_min_dimensions": WATCH_MIN_DIMENSIONS, "fire_only": FIRE_ONLY,
            "figures": {k: list(v) for k, v in FIGURES.items()}}  # fmt: skip


def policy_sha256(path: Path = RULES) -> str:
    return hashlib.sha256(json.dumps(policy(path), sort_keys=True).encode()).hexdigest()


def _inputs(text: str, where: str) -> tuple[Input, ...]:
    out = []
    for part in (p.strip() for p in text.split(";")):
        tool, _, rest = part.partition(":")
        figure, _, year = rest.partition("@")
        if tool not in TOOLS or figure not in FIGURES[tool] or year not in YEARS:
            raise ValueError(f"{where}: input {part!r} must be tool:figure@latest|prior with a known tool and figure")
        out.append(Input(tool, figure, year))
    return tuple(out)


def read_rules(path: Path = RULES) -> tuple[Rule, ...]:
    """The rules, checked: S1 to S7 in order, known dimensions and tests, the threshold count each test needs, anchors
    only where the eligibility rule puts them, and both years for every change test."""
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != FIELDS:
            raise ValueError(f"{path}: header must be {','.join(FIELDS)}")
        rows = list(reader)
    if [r["signal"] for r in rows] != list(SIGNALS):
        raise ValueError(f"{path}: signals must be {', '.join(SIGNALS)} in order")
    out = []
    for r in rows:
        where = f"{path} {r['signal']}"
        if r["dimension"] not in DIMENSIONS:
            raise ValueError(f"{where}: unknown dimension {r['dimension']!r}")
        if r["anchor"] not in ("yes", "no") or (r["anchor"] == "yes") != (ANCHORS.get(r["signal"]) == r["dimension"]):
            raise ValueError(f"{where}: only S2 (profitability) and S4 (funding) anchor eligibility")
        if r["test"] not in TESTS:
            raise ValueError(f"{where}: unknown test {r['test']!r}")
        try:
            thresholds = tuple(Decimal(t.strip()) for t in r["threshold"].split(";"))
        except InvalidOperation as exc:
            raise ValueError(f"{where}: threshold {r['threshold']!r} is not a number") from exc
        if len(thresholds) != TESTS[r["test"]]:
            raise ValueError(f"{where}: {r['test']} needs {TESTS[r['test']]} threshold(s)")
        if r["unit"] not in UNITS:
            raise ValueError(f"{where}: unknown unit {r['unit']!r}")
        inputs = _inputs(r["inputs"], where)
        if r["test"] in CHANGE_TESTS and {i.year for i in inputs} != set(YEARS):
            raise ValueError(f"{where}: a change needs the latest and the prior year")
        if not r["clears_when"].strip() or not r["meaning"].strip():
            raise ValueError(f"{where}: clears_when and meaning are required")
        out.append(Rule(r["signal"], r["dimension"], r["anchor"] == "yes", r["test"], thresholds, r["unit"], inputs,
                        r["clears_when"], r["meaning"]))  # fmt: skip
    for dim in DIMENSIONS:
        if not any(rule.dimension == dim for rule in out):
            raise ValueError(f"{path}: dimension {dim} has no signal")
    return tuple(out)


@dataclass(frozen=True)
class Eligibility:
    eligible: bool
    assessable: tuple[str, ...]  # dimensions, in DIMENSIONS order
    anchors: tuple[str, ...]  # anchoring signals that are assessable
    why: str


def eligibility(rules: tuple[Rule, ...], states: dict[str, str]) -> Eligibility:
    """The frozen eligibility rule (RRR1, SSS3) applied to each signal's state; a signal without a state is
    unavailable."""
    for s, state in states.items():
        if s not in SIGNALS or state not in (FIRED, CLEARED, UNAVAILABLE):
            raise ValueError(f"unknown signal or state: {s}={state}")
    known = {r.signal for r in rules if states.get(r.signal, UNAVAILABLE) != UNAVAILABLE}
    assessable = tuple(d for d in DIMENSIONS if any(r.dimension == d and r.signal in known for r in rules))
    anchors = tuple(r.signal for r in rules if r.anchor and r.signal in known)
    if len(assessable) < MIN_DIMENSIONS:
        return Eligibility(False, assessable, anchors, f"{len(assessable)} of {MIN_DIMENSIONS} dimensions assessable")
    if not anchors:
        return Eligibility(False, assessable, anchors, "neither S2 (profitability) nor S4 (funding) is assessable")
    return Eligibility(True, assessable, anchors, "")
