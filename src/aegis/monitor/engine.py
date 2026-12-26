"""The monitor's input QA and signal engine, and the G4 count applied again (M4 slice 5b; Codex RRR, SSS, TTT; D-157).

Applies the rules frozen in slice 5a (``aegis.monitor.rules``, one policy hash) and nothing else:

* inputs: each rule's figures as slices 4b to 4e compute them, the latest year from the latest 10-K and the prior
  year from the previous 10-K's own figures (as filed); proxy flags are carried to the signal;
* a change needs consecutive full fiscal years and no comparability break on that signal's own inputs; S7 needs a
  positive prior revenue;
* exact decimal arithmetic on unrounded figures, boundaries as frozen; an unavailable input makes the signal
  unavailable, never cleared;
* eligibility and the watchlist as frozen; an ineligible issuer is "not assessed" and leaves the G4 count, which is
  applied again with ``rank.counted`` over the gate's admitted issuers.

A rule-based monitor: not a rating, a recommendation or a probability of default.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from aegis.monitor import rules as mr
from aegis.treasury import funding as tfu
from aegis.treasury import fx as tfx
from aegis.treasury import leverage as tle
from aegis.treasury import rates as tra
from aegis.treasury.inputs import Extract
from aegis.universe import admit, groups, rank

ON, OFF, INDETERMINATE, NOT_ASSESSED = "on", "off", "indeterminate", "not assessed"


def figures(got: Extract) -> dict[tuple[str, str], tfu.Figure]:
    """The figures rules may read, from one 10-K, computed by the slices' own functions."""
    out: dict[tuple[str, str], tfu.Figure] = {}
    f, r, x, y = tfu.funding(got), tra.rates(got), tfx.fx(got, None), tle.year(got)
    lev = tle.leverage([got])
    for tool, source in (
        ("funding", f.figures),
        ("rates", r.figures),
        ("fx", x.figures),
        ("leverage", {**y, **lev.figures}),
    ):
        for name in mr.FIGURES[tool]:
            if name in source:
                out[(tool, name)] = source[name]
    return out


def breaks(newer: Extract, older: Extract, measures: tuple[str, ...]) -> list[str]:
    """The newer 10-K's prior-year figures against the older 10-K's own, for these measures only (SSS4)."""
    found = []
    for m in measures:
        then, own = newer.get(m, -1), older.get(m, 0)
        used_then, used_own = tfu._usable(then), tfu._usable(own)
        if used_then and used_own:
            if abs(then.value - own.value) > tle._half_unit(then.decimals) + tle._half_unit(own.decimals):
                found.append(
                    f"{m}: {own.value} in the {older.fiscal_year_end} 10-K, {then.value} as shown a year later"
                )
        elif used_then != used_own:
            found.append(f"{m}: usable in only one of the two 10-Ks")
    return found


@dataclass(frozen=True)
class Signal:
    signal: str
    dimension: str
    state: str
    values: tuple[Decimal | None, ...]
    proxy: bool
    why: str


@dataclass
class Snapshot:
    """One issuer's rule inputs: (tool, figure, year) -> Figure, and why a change cannot be compared."""

    values: dict[tuple[str, str, str], tfu.Figure] = field(default_factory=dict)
    not_comparable: dict[str, str] = field(default_factory=dict)  # signal -> reason
    bounds: set[tuple[str, str, str]] = field(default_factory=set)  # inputs that can fire a signal but never clear it
    fiscal_years: dict[str, int] = field(default_factory=dict)  # "latest"/"prior" -> fiscal year of the 10-K


def _bound(tool: str, name: str, fig: tfu.Figure, debt_proxy: bool) -> bool:
    rule = mr.FIRE_ONLY.get(f"{tool}:{name}")
    if rule == "always":
        return True
    if rule == "when it or debt due is a proxy":
        return fig.proxy or debt_proxy
    if rule == "when a proxy":
        return fig.proxy
    return False


def snapshot(latest: Extract, prior: Extract | None) -> Snapshot:
    s = Snapshot()
    for year, got in (("latest", latest), ("prior", prior)):
        if got is None:
            continue
        s.fiscal_years[year] = got.fiscal_year_end.year
        debt_proxy = tfu.funding(got)["debt_due_12m"].proxy
        for (tool, name), fig in figures(got).items():
            s.values[(tool, name, year)] = fig
            if _bound(tool, name, fig, debt_proxy):
                s.bounds.add((tool, name, year))
    if prior is None:
        for sig in mr.COMPARE:
            s.not_comparable[sig] = "no earlier 10-K usable at the as-of date"
        return s
    gap = (
        (latest.fiscal_year_end - prior.fiscal_year_end).days
        if latest.fiscal_year_end and prior.fiscal_year_end
        else None
    )
    for sig, measures in mr.COMPARE.items():
        if gap is None or not mr.YEAR_GAP_DAYS[0] <= gap <= mr.YEAR_GAP_DAYS[1]:
            s.not_comparable[sig] = (
                f"fiscal year ends {prior.fiscal_year_end} and {latest.fiscal_year_end} are not consecutive"
            )
            continue
        found = breaks(latest, prior, measures)
        if found:
            s.not_comparable[sig] = "comparability break: " + "; ".join(found)
    return s


def _get(s: Snapshot, i: mr.Input) -> tfu.Figure:
    return s.values.get((i.tool, i.figure, i.year)) or tfu.Figure(
        i.figure, None, why=f"{i.tool} {i.figure} not computed"
    )


def evaluate(rule: mr.Rule, s: Snapshot) -> Signal:
    """One frozen rule on one snapshot (TTT2)."""
    figs = [_get(s, i) for i in rule.inputs]
    values = tuple(f.value for f in figs)
    proxy = any(f.proxy for f in figs if f.available)

    bound = [f"{i.tool} {i.figure} ({i.year})" for i in rule.inputs if (i.tool, i.figure, i.year) in s.bounds]

    def out(state, why=""):
        if state == mr.CLEARED and bound:  # a bound can establish a breach, never clearance (TTT2)
            return Signal(rule.signal, rule.dimension, mr.UNAVAILABLE, values, proxy,
                          f"not cleared: {', '.join(bound)} only a bound")  # fmt: skip
        return Signal(rule.signal, rule.dimension, state, values, proxy, why)

    missing = "; ".join(
        f"{i.tool} {i.figure} ({i.year}): {f.why or 'unavailable'}"
        for i, f in zip(rule.inputs, figs, strict=True)
        if not f.available
    )
    t, limit = rule.test, rule.thresholds[0]
    if t == "below_either":  # S3: any known breach fires; clearing needs every leg measured and clear
        known = [(f.value, lim) for f, lim in zip(figs, rule.thresholds, strict=True) if f.available]
        if any(v < lim for v, lim in known):
            return out(mr.FIRED)
        return out(mr.CLEARED) if len(known) == len(figs) else out(mr.UNAVAILABLE, missing)
    if t == "need_above_cash":  # S4
        need, cash = figs
        if not need.available:
            return out(mr.UNAVAILABLE, missing)
        if need.value <= 0:  # a lower-bound need of zero or less proves nothing (TTT2)
            return out(mr.CLEARED, "self-funded: no need after dividends")
        if not cash.available:
            return out(mr.UNAVAILABLE, missing)
        return out(mr.FIRED if need.value > cash.value else mr.CLEARED)
    if missing:
        return out(mr.UNAVAILABLE, missing)
    if t in mr.CHANGE_TESTS:
        if rule.signal in s.not_comparable:
            return out(mr.UNAVAILABLE, s.not_comparable[rule.signal])
        by_year = {i.year: f.value for i, f in zip(rule.inputs, figs, strict=True)}
        latest, prior = by_year["latest"], by_year["prior"]
        if t == "increase_at_least":
            return out(mr.FIRED if latest - prior >= limit else mr.CLEARED)
        if prior <= 0:
            return out(mr.UNAVAILABLE, f"prior {rule.inputs[0].figure} is not positive")
        return out(mr.FIRED if prior - latest >= limit * prior else mr.CLEARED)
    (value,) = values
    if t == "at_most":
        return out(mr.FIRED if value <= limit else mr.CLEARED)
    if t == "below":
        return out(mr.FIRED if value < limit else mr.CLEARED)
    raise ValueError(f"{rule.signal}: unknown test {t}")


@dataclass(frozen=True)
class Assessment:
    signals: tuple[Signal, ...]
    eligibility: mr.Eligibility
    watch: str
    why: str


def _on(fired: list[Signal]) -> bool:
    return (
        any(x.signal in mr.WATCH_ALONE for x in fired) or len({x.dimension for x in fired}) >= mr.WATCH_MIN_DIMENSIONS
    )


def assess(rules: tuple[mr.Rule, ...], s: Snapshot) -> Assessment:
    """Every signal, the eligibility rule and the watchlist state (TTT3)."""
    signals = tuple(evaluate(r, s) for r in rules)
    e = mr.eligibility(rules, {x.signal: x.state for x in signals})
    if not e.eligible:
        return Assessment(signals, e, NOT_ASSESSED, e.why)
    fired = [x for x in signals if x.state == mr.FIRED]
    if _on(fired):
        return Assessment(signals, e, ON, ", ".join(x.signal for x in fired) + " fired")
    if _on(fired + [x for x in signals if x.state == mr.UNAVAILABLE]):
        return Assessment(signals, e, INDETERMINATE, "unavailable signals could put it on the watchlist")
    return Assessment(signals, e, OFF, "")


@dataclass(frozen=True)
class Count:
    status: str  # met, release, spent
    counted: tuple[rank.Ranked, ...]
    next_tier: str
    message: str
    figures: dict[str, int] = field(default_factory=dict)  # design v2: the count with and without the group rule


def recount_v2(admitted: list[rank.Ranked], ineligible: set[int], pairs: list[tuple[int, int]]) -> Count:
    """Design v2's one recount (D-221, D-224): the eligible issuers, only the highest-ranked of each business, then
    ``rank.counted``. It is final either way. The figures are the actual counts under the cap, also below 20: the
    result's, without the one-business rule, and, as information only, with the mergers that closed by the cutoff
    joined too (Codex BAF1, BAF3)."""
    eligible = [r for r in admitted if r.candidate.cik not in ineligible]
    best = lambda joined: rank.counted(groups.one_per_business(eligible, joined), floor=1)  # noqa: E731
    counted = best(pairs)
    figures = {"eligible": len(eligible), "businesses": len(groups.one_per_business(eligible, pairs)),
               "counted": len(counted), "counted_without_the_rule": len(best([])),
               "counted_with_mergers_joined": len(best([*pairs, *groups.MERGED])),
               "needed": rank.COUNT_FLOOR}  # fmt: skip
    said = (f"{figures['eligible']} eligible issuers, {figures['businesses']} businesses; {len(counted)} count under "
            f"the one-third cap, {rank.COUNT_FLOOR} needed ({figures['counted_without_the_rule']} without the "
            f"one-business rule; for information, {figures['counted_with_mergers_joined']} with the mergers closed by "
            "the cutoff joined): G4")  # fmt: skip
    if len(counted) >= rank.COUNT_FLOOR:
        said += "'s universe condition is met under amended design v2"
        return Count("met", tuple(counted), "", said, figures)
    said += " stays failed under amended design v2, and the search ends"
    return Count("spent", tuple(counted), "", said, figures)


def recount(admitted: list[rank.Ranked], ineligible: set[int], released: list[str]) -> Count:
    """The G4 count applied again (RRR1, TTT4): ``rank.counted`` over the admitted issuers less the ineligible; when
    fewer than 20 count, the next unreleased reserve tier is named (its download is Guohuan's call)."""
    kept = [r for r in admitted if r.candidate.cik not in ineligible]
    counted = rank.counted(kept)
    if counted:
        return Count("met", tuple(counted), "", f"{len(counted)} count after the monitor's input QA: G4's universe "
                     "condition is still met")  # fmt: skip
    left = [t for t in admit.TIER_ORDER if t not in released]
    if left:
        return Count("release", (), left[0], f"fewer than {rank.COUNT_FLOOR} count after the monitor's input QA "
                     f"({len(kept)} eligible admitted): release {left[0]}; its download is Guohuan's call")  # fmt: skip
    return Count("spent", (), "", f"the reserve is spent and fewer than {rank.COUNT_FLOOR} count: G4 fails")


def choose_pair(cik: int, name: str, zips, ten_ks, as_of):
    """The latest 10-K usable at the as-of close and the one before it, both chosen among those usable at that close
    (RRR4): a later filing can never change them. Returns (latest Choice, prior Choice or None)."""
    from aegis.treasury import inputs as tin

    latest = tin.choose(cik, name, zips, ten_ks, as_of)
    if latest.zip is None:
        return latest, None
    prior = tin.choose(cik, name, [z for z in zips if z != latest.zip], ten_ks, as_of)
    return latest, (prior if prior.zip is not None else None)


# The universe run (slice 5c; Codex UUU)

WATCH_ORDER = {ON: 0, INDETERMINATE: 1, OFF: 2, NOT_ASSESSED: 3}


def breadth(a: Assessment | None) -> int:
    """Distinct risk dimensions with a fired signal."""
    return 0 if a is None else len({x.dimension for x in a.signals if x.state == mr.FIRED})


def watch_of(a: Assessment | None) -> str:
    return NOT_ASSESSED if a is None else a.watch


def order_key(position: int, a: Assessment | None) -> tuple[int, int, int]:
    """Watchlist first, then breadth, then rank position (RRR3)."""
    return WATCH_ORDER[watch_of(a)], -breadth(a), position


def bound_inputs(rule: mr.Rule, s: Snapshot) -> list[str]:
    """The rule's inputs that are only bounds, per input (UUU2): a proxy flag alone misses partial exposures."""
    return [f"{i.tool}:{i.figure}@{i.year}" for i in rule.inputs if (i.tool, i.figure, i.year) in s.bounds]


CSV_FIELDS = ("position", "tier", "cik", "name", "counted", "reference", "accession", "prior_accession", "watch",
              "watch_why", "signal", "dimension", "anchor", "state", "inputs", "values", "proxy", "bound",
              "why")  # fmt: skip


def csv_rows(base: dict[str, str], rules: tuple[mr.Rule, ...], s: Snapshot | None, a: Assessment | None,
             why: str = "") -> list[dict[str, str]]:  # fmt: skip
    """One row per signal (an issuer with no usable 10-K gets one row with no signal)."""
    watch = watch_of(a)
    head = {**base, "watch": watch, "watch_why": a.why if a is not None else why}
    if a is None or s is None:
        return [{**head, **dict.fromkeys(CSV_FIELDS[10:], "")}]
    out = []
    for rule, x in zip(rules, a.signals, strict=True):
        out.append({**head, "signal": x.signal, "dimension": x.dimension, "anchor": "yes" if rule.anchor else "no",
                    "state": x.state,
                    "inputs": "; ".join(f"{i.tool}:{i.figure}@{i.year}" for i in rule.inputs),
                    "values": "; ".join("" if v is None else str(v) for v in x.values),
                    "proxy": "yes" if x.proxy else "no", "bound": "; ".join(bound_inputs(rule, s)),
                    "why": x.why})  # fmt: skip
    return out
