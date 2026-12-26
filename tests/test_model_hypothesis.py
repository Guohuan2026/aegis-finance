"""G2's invariant suite (increment 3): Hypothesis looks for a case that breaks an accounting invariant.

Every invariant of VALIDATION §2 is recomputed from the published tables (model_invariants.py), over:
- each scenario template (bear, base, bull) on a synthetic company of three sizes, its opening cash, short-term
  debt, notes, revolver and repurchase bridge drawn too, under the model's interest convention and, up to
  HSY's size, under the average-balance benchmark;
- each template on Hershey's own FY2025 balance sheet, cited debt and repurchase bridge (committed fixture);
- anything an assumption set may hold (`assumptions.KEYS`), for one to ten years: it projects with every
  invariant, or is refused in the year, and for the balance, recomputed here from its drivers.

Each counts at least 1,000 distinct projections, by their published results, and must reach the situations it
names. The seeds are fixed, so the
same code and Hypothesis version draw the same examples (Hypothesis also tries constants from the project's
source, so a change to the model can change some). The last tests show that the suite can fail. To search
further, with new random examples:

    AEGIS_HYPOTHESIS_EXAMPLES=20000 python -m pytest tests/test_model_hypothesis.py -k invariant
"""

from __future__ import annotations

import functools
import hashlib
import math
import os
import pickle
import random
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta

import pandas as pd
import pytest
from hypothesis import HealthCheck, Phase, assume, find, given, seed, settings
from hypothesis import strategies as st
from model_invariants import (
    COMMON,
    HORIZON,
    IMPAIRMENTS,
    SHARES,
    TEMPLATES,
    assert_invariants,
    measure,
    tolerance,
    year_end,
)
from model_support import BASE_DATE, BASE_ITEMS, BS_2024, CIK, direct_history
from test_model_hsy import BUYBACKS, DEBT, DRAFTS, HSY, NOV, connect

from aegis import buybacks, cli, debt
from aegis.model import assumptions as asm
from aegis.model import authorization, engine, schedules
from aegis.model.authorization import Authorization, Known, Program
from aegis.model.history import History, load_history
from aegis.model.schedules import DebtSchedule, Tranche

EXAMPLES = 1_000  # G2: at least this many distinct ones per scenario
RUNS = 1_250  # Hypothesis repeats some examples
EXPLORE = int(os.environ.get("AEGIS_HYPOTHESIS_EXAMPLES", "0"))
SETTINGS = settings(
    max_examples=EXPLORE or RUNS, database=None, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)
SCALES = (1.0, 12.0, 500.0)  # revenue of $1bn, $12bn (HSY's size) and $500bn
BENCHMARK_SCALES = SCALES  # every scale since O9 B (D-056); before it, $500bn could refuse to settle (L57)
CHARGED = ("ppe_net", "intangibles", "goodwill")  # the carrying balances charges reduce, in the engine's order
BRIDGE = {"buybacks_offset": (0.0, 50.0), "buyback_new_authorization": (0.0, 100.0)}
TENOR = (1, 12)  # refinance_tenor_years, whole years
# On Hershey's position only (Codex AA1, D-060): amortization up to 9 per $1bn of revenue, to cover the 10-K's
# estimate in the H5 sets (93.8 to 99.9 $m, 8.54 per $1bn of FY2025 revenue). Hershey's intangibles (2,475.7 $m)
# absorb five years of it plus the impairment range (760 $m), so no drawn set is refused for it; the synthetic
# company keeps COMMON's 0 to 6, which its intangibles of 50 bound (model_invariants.py).
HERSHEY = {"amortization": (0.0, 9.0)}
Paths = st.SearchStrategy[list[float]]
NO_ROWS = pd.DataFrame()


@dataclass(frozen=True)
class Case:
    """One projection's inputs; dollar amounts are already multiplied by `scale`."""

    company: str  # synthetic | hershey
    opening: dict[str, float]  # the synthetic balance sheet's lines that differ, before scaling
    values: dict[str, list[float]]
    debt: DebtSchedule
    auth: Authorization | None
    scale: float

    @property
    def history(self) -> History:
        return hershey()[0] if self.company == "hershey" else direct_history(self.opening, self.scale)

    def assumptions(self, scenario: str) -> asm.AssumptionSet:
        values = BASE_ITEMS | self.values  # every driver; the drawn ones win
        items = {k: {"values": v, "basis": "judgment:test"} for k, v in values.items()}
        return asm.build(cik=self.history.cik, scenario=scenario, as_of=self.history.as_of,
                         horizon_years=len(self.values["revenue_growth"]), items=items)  # fmt: skip

    def project(self, basis: str = "opening"):
        aset = self.assumptions("mechanical" if self.auth else "test")  # the bridge cuts only a mechanical set
        return engine.project(self.history, aset, self.debt, interest_basis=basis, authorization=self.auth)

    def broken(self, m) -> list[str]:
        """The names of the invariants a projection of this case breaks."""
        return [v.name for v in measure(m, self.debt, self.values, self.auth)[0]]


def seeded(name: str):
    """A fixed seed, or none in an exploring run."""
    return (lambda f: f) if EXPLORE else seed(f"aegis-m2-{name}")


# Strategies, each built once. A driver's path is one sustained value or a new one each year, and the exact
# boundaries (0, 1, year ends, a leap day) are common.
def path(low: float, high: float, years: int) -> Paths:
    each_year = st.lists(st.floats(low, high), min_size=years, max_size=years)
    return st.one_of(st.floats(low, high).map(lambda x: [x] * years), each_year)


def or_zeros(strategy: Paths, years: int) -> Paths:
    return st.one_of(st.just([0.0] * years), strategy)


@functools.cache
def or_zero(high: float) -> st.SearchStrategy[float]:
    return st.one_of(st.just(0.0), st.floats(0, high))


@functools.cache
def dates(days: int) -> st.SearchStrategy[date]:
    """A date up to `days` after the base date, often a year end, the day after one, or a leap day."""
    first, last = BASE_DATE + timedelta(days=1), BASE_DATE + timedelta(days=days)
    ends = [year_end(BASE_DATE, t) for t in range(1, days // 365 + 1)]
    edges = [first, *ends, *(d + timedelta(days=1) for d in ends), date(2028, 2, 29)]
    return st.one_of(st.sampled_from([d for d in edges if d <= last]), st.dates(first, last))


def ranges_of(template: str, company: str = "synthetic") -> dict[str, tuple[float, float]]:
    """A template's ranges before scaling: COMMON, Hershey's wider ones on its position, then the template's."""
    return COMMON | (HERSHEY if company == "hershey" else {}) | TEMPLATES[template]


@functools.cache
def drivers(template: str, company: str = "synthetic") -> st.SearchStrategy[dict[str, list[float]]]:
    """A template's drivers, before scaling."""
    years, ranges = HORIZON, ranges_of(template, company)
    strategies = {k: path(low, high, years) for k, (low, high) in ranges.items()}
    strategies |= {k: or_zeros(strategies[k], years) for k in (*IMPAIRMENTS, "loss_tax_benefit_rate", "min_cash")}
    strategies |= {k: st.one_of(st.just([0.0] * years), st.just([1.0] * years), strategies[k]) for k in SHARES}
    strategies["refinance_tenor_years"] = st.integers(*TENOR).map(lambda n: [float(n)] * years)
    return st.fixed_dictionaries(strategies)


BRIDGE_DRIVERS = st.fixed_dictionaries({k: or_zeros(path(*r, HORIZON), HORIZON) for k, r in BRIDGE.items()})
# Anything a set may hold. Dollar drivers without a limit are drawn up to the size of revenue, and charges
# often enough below the carrying balances for both outcomes, projected and refused, to be common.
CHARGES = {"amortization": 12.0, "impairment_goodwill": 30.0, "impairment_intangibles": 8.0, "impairment_ppe": 60.0}
WRITE_OFFS = {f"impairment_{k}": float(BS_2024[k]) for k in ("goodwill", "intangibles")}


@functools.cache
def anything(years: int) -> st.SearchStrategy[dict[str, list[float]]]:
    strategies = {}
    for key, spec in asm.KEYS.items():
        low, high = max(spec.low, -1_000.0), min(spec.high, CHARGES.get(key, 1_000.0))
        ends = st.one_of(st.just([low] * years), st.just([high] * years))
        strategies[key] = st.one_of(ends, path(low, high, years))
    for key, high in CHARGES.items():
        strategies[key] = st.one_of(or_zeros(path(0, high / 8, years), years), path(0, high, years))
    for key, balance in WRITE_OFFS.items():  # all of it in the first year: to exactly zero, so not refused
        strategies[key] = st.one_of(strategies[key], st.just([balance] + [0.0] * (years - 1)))
    tenor = asm.KEYS["refinance_tenor_years"]
    whole = st.integers(int(tenor.low), int(tenor.high))
    strategies["refinance_tenor_years"] = whole.map(lambda n: [float(n)] * years)
    return st.fixed_dictionaries(strategies)


UNIT, COUPON, OTHER, CASH = st.floats(0, 1), st.floats(0, 0.09), st.floats(-10, 30), st.floats(0, 400)
CUTS, COIN, ENDED = st.lists(UNIT, max_size=3), st.booleans(), st.integers(0, 400)
COMMITMENT, THREE_IN_FOUR = st.floats(50, 500), st.sampled_from([True, True, True, False])


@st.composite
def debts(draw, years: int) -> DebtSchedule:
    """Up to four notes and other debt of 400 in all, three short-term tiers, and a revolver that may end."""
    other = draw(OTHER)
    cuts = sorted(x * (400 - other) for x in draw(CUTS))
    notes = tuple(
        Tranche(f"t{n}", high - low, draw(COUPON), draw(dates(3000)))
        for n, (low, high) in enumerate(zip([0.0, *cuts], [*cuts, 400 - other], strict=True))
    )
    revolver, cp, bank = draw(or_zero(150)), draw(or_zero(100)), draw(or_zero(100))
    capacity = draw(COMMITMENT) if draw(THREE_IN_FOUR) else 0.0
    revolver = min(revolver, capacity)  # O8 B (D-056): opening draws above their own commitment are refused
    expiry = draw(dates(366 * (years + 1))) if draw(COIN) else None
    if not revolver and not cp and draw(COIN):  # a facility that had already ended
        expiry = BASE_DATE - timedelta(days=draw(ENDED))
    return DebtSchedule(BASE_DATE, "synthetic", notes, cp, bank, revolver, capacity, other, expiry)


@st.composite
def bridges(draw) -> Authorization:
    """A repurchase bridge (J6, K4): a program left at the base date, perhaps one approved later, and perhaps
    purchases already disclosed in the first year."""
    remaining = draw(or_zero(600))
    programs = [Program("2023-01", remaining, 0.0, None, 1, "10-K")]
    if draw(COIN):
        t = draw(st.integers(1, HORIZON))
        programs.append(Program("later", draw(or_zero(400)), 0.0, date(BASE_DATE.year + t, 6, 30), t, "10-Q"))
    known = ()
    if draw(COIN):
        first_quarter = date(BASE_DATE.year + 1, 3, 31)
        known = (Known(1, draw(UNIT) * remaining, draw(or_zero(100)), first_quarter, 0.0, "10-Q"),)
    return Authorization(CIK, BASE_DATE, "10-K", tuple(programs), known, {}, {}, {}, "", NO_ROWS)


def opening_sheet(cash: float, short_term: float) -> dict[str, float]:
    """The synthetic balance sheet with this cash and short-term debt; equity absorbs both, so it foots."""
    assets = BS_2024["total_assets"] - BS_2024["cash"] + cash
    extra = short_term - BS_2024["short_term_debt"]
    liabilities = BS_2024["total_liabilities"] + extra
    return {"cash": cash, "total_current_assets": BS_2024["total_current_assets"] - BS_2024["cash"] + cash,
            "total_assets": assets, "short_term_debt": short_term,
            "total_current_liabilities": BS_2024["total_current_liabilities"] + extra,
            "total_liabilities": liabilities, "total_equity": assets - liabilities,
            "total_liabilities_and_equity": assets}  # fmt: skip


def dollars(values: dict[str, list[float]], scale: float) -> dict[str, list[float]]:
    return {k: [x * scale for x in v] if asm.KEYS[k].unit == "usd_m" else v for k, v in values.items()}


def synthetic(values: dict, cash: float, d: DebtSchedule, auth: Authorization | None, scale: float) -> Case:
    """The synthetic company with every dollar amount times `scale`; rates, days and shares unchanged."""
    opening = opening_sheet(cash, d.short_term_opening)
    notes = tuple(replace(n, principal=n.principal * scale) for n in d.tranches)
    d = replace(d, tranches=notes, cp_opening=d.cp_opening * scale, bank_opening=d.bank_opening * scale,
                revolver_opening=d.revolver_opening * scale, capacity=d.capacity * scale,
                other_debt=d.other_debt * scale)  # fmt: skip
    if auth:
        programs = tuple(replace(p, amount=p.amount * scale) for p in auth.programs)
        known = tuple(replace(k, program=k.program * scale, offset=k.offset * scale) for k in auth.known)
        auth = replace(auth, programs=programs, known=known)
    return Case("synthetic", opening, dollars(values, scale), d, auth, scale)


@st.composite
def cases(draw, template: str, scales: tuple[float, ...] = SCALES) -> Case:
    """A scenario template on a synthetic company, half of them with a repurchase bridge."""
    values, auth = draw(drivers(template)), None
    if draw(COIN):
        values, auth = values | draw(BRIDGE_DRIVERS), draw(bridges())
    return synthetic(values, draw(CASH), draw(debts(HORIZON)), auth, draw(st.sampled_from(scales)))


@functools.cache
def hershey() -> tuple[History, DebtSchedule, Authorization]:
    """Hershey as of 2026-11-28 from the committed fixture: the FY2025 balance sheet, its cited debt, and the
    repurchase bridge with the purchases disclosed by then."""
    con = connect()
    history = load_history(con, HSY, NOV)
    rows = buybacks.read_authorizations(BUYBACKS)
    bridge = authorization.load(rows, history, cli._usable_accessions(con, rows.accession, NOV))
    con.close()
    return history, schedules.from_instruments(debt.read_instruments(DEBT), history), bridge


@st.composite
def hershey_cases(draw, template: str) -> Case:
    """The same template on Hershey's own opening position, its dollar ranges in proportion to revenue."""
    history, schedule, bridge = hershey()
    scale = history.require("revenue", history.base_year) / 1_000
    values = draw(drivers(template, "hershey")) | draw(BRIDGE_DRIVERS)
    return Case("hershey", {}, dollars(values, scale), schedule, bridge if draw(COIN) else None, scale)


@st.composite
def admissible(draw) -> Case:
    years = draw(st.integers(1, asm.MAX_HORIZON))
    return synthetic(draw(anything(years)), draw(CASH), draw(debts(years)), None, draw(st.sampled_from(SCALES)))


def exhausted(case: Case) -> tuple[int, str] | None:
    """The first year, and carrying balance, the set's charges would take below zero (J4, K2), recomputed
    from the drivers; None if none. A balance within rounding of the limit is skipped."""
    history = case.history
    revenue = history.require("revenue", history.base_year)
    balance = {k: history.require(k, history.base_year) for k in CHARGED}
    for t in range(len(case.values["revenue_growth"])):
        a = {k: v[t] for k, v in case.values.items()}
        revenue *= 1 + a["revenue_growth"]
        closing = {
            "ppe_net": balance["ppe_net"] + a["capex_pct_revenue"] * revenue
            - a["depreciation_rate"] * balance["ppe_net"] - a["impairment_ppe"],
            "intangibles": balance["intangibles"] - a["amortization"] - a["impairment_intangibles"],
            "goodwill": balance["goodwill"] - a["impairment_goodwill"],
        }  # fmt: skip
        for k in CHARGED:
            limit = -tolerance(balance[k], closing[k])
            assume(abs(closing[k] - limit) > 1e-9 + 1e-14 * balance[k])
            if closing[k] < limit:
                return history.base_year + t + 1, k
        balance = closing
    return None


def project_or_refuse(case: Case):
    """The projection, or None where the set had to be refused and was, in that year and for that balance."""
    expected = exhausted(case)
    try:
        m = case.project()
    except ValueError as exc:
        assert expected is not None and f"FY{expected[0]}: the set drives {expected[1]} from" in str(exc), str(exc)
        return None
    assert expected is None, expected
    return m


def check_explicit_set(m, case: Case) -> None:
    """The same values as an explicit set (a bear, base or bull set, not the mechanical one) are refused exactly
    when the mechanical plan had to cut or lift them, and otherwise give the same plan (K4, L5)."""
    plan, limit = m.buybacks, authorization.TOL
    changes = [plan.loc["program_cut"].max(), (plan.loc["program_known"] - plan.loc["program_assumed"]).max(),
               (plan.loc["offset_known"] - plan.loc["offset_assumed"]).max()]  # fmt: skip
    assume(all(abs(x - limit) > 1e-9 for x in changes))  # rounding decides on the limit itself
    try:
        explicit = authorization.plan(case.auth, case.assumptions("base"))
    except ValueError:
        assert max(changes) > limit, changes
    else:
        assert max(changes) <= limit, changes
        pd.testing.assert_frame_equal(explicit.set_axis(plan.columns, axis=1), plan)


def situations(m, case: Case) -> set[str]:
    """What happened in a projection, so that a run can show which situations it reached."""
    v, inc, cf = (dict(zip(x.index, x.to_numpy(), strict=True)) for x in (m.valve, m.income_statement, m.cash_flow))
    ids = set(m.debt.instrument_id)
    ebitda = inc["operating_income"] - inc["impairment"] + cf["depreciation"] + cf["amortization"]
    losses = [b for loss, b in zip(inc["pretax_income"], case.values["loss_tax_benefit_rate"], strict=True) if loss < 0]
    seen = {
        "draw": v["draw"].max() > 0,
        "repayment": v["repay_revolver"].max() > 0,
        "revolver used up": ((v["draw"] > 0) & (v["draw"] == v["available"])).any(),
        "cash below the minimum": v["min_cash_shortfall"].max() > 0,
        "funding gap": v["funding_gap"].max() > 0,
        "debt-service shortfall": v["debt_service_shortfall"].max() > 0,
        "revolver matures": case.debt.capacity > 0 and v["capacity"].min() == 0,
        "debt due at its maturity": v["due_at_expiry"].max() > 0,
        "draws refinanced": "revolver/refi" in ids,
        "paper rolled over": ((v["cp_closing"] > 0) & (v["capacity"] == 0)).any(),
        "bank borrowings due": v["bank_due"].max() > 0,
        "note re-issued": cf["ltd_issued"].max() > 0,
        "note re-issued twice": any(x.endswith("/refi/refi") for x in ids),
        "note repaid": (cf["ltd_repaid"] + cf["ltd_issued"]).min() < 0,
        "EBITDA zero or negative": ebitda.min() <= 0,
        "loss without a tax benefit": 0 in losses,
        "loss with a tax benefit": any(losses),
        "impairment": inc["impairment"].min() < 0,
        "unbacked paper at the start": case.debt.unbacked_cp > 0,  # O8 B (D-056)
    }
    if m.buybacks is not None:
        plan = dict(zip(m.buybacks.index, m.buybacks.to_numpy(), strict=True))
        seen["repurchases cut"] = plan["program_cut"].max() > 0
        seen["disclosed purchases above the set's"] = (plan["program_known"] > plan["program_assumed"]).any()
    return {k for k, hit in seen.items() if hit}


def fingerprint(m) -> bytes:
    """The published projection, exactly. An example counts as distinct only when the model's results differ, so
    inputs that differ only where the model ignores them count once (O4 as amended by Codex, D-044)."""
    tables = (m.balance_sheet, m.income_statement, m.cash_flow, m.valve, m.debt, m.buybacks)
    return hashlib.blake2b(
        pickle.dumps([t if t is None else (t.index, t.columns, t.to_numpy()) for t in tables])
    ).digest()


class Tally:
    """The distinct projections of a run, what they reached and the largest residuals."""

    def __init__(self):
        self.cases: dict[str, str] = {}  # input hash -> the case
        self.results: set[bytes] = set()  # the fingerprints of the distinct projections
        self.projected, self.refused = 0, set()
        self.reached: Counter[str] = Counter()
        self.worst: dict[str, float] = {}

    def add(self, case: Case, m) -> None:
        text = repr(replace(case, values=dict(sorted(case.values.items()))))
        if m is None:
            self.refused.add(text)
            return
        assert self.cases.setdefault(m.input_hash, text) == text, "two different inputs share a hash"
        if (key := fingerprint(m)) not in self.results:
            self.results.add(key)
            self.projected += 1
            self.reached.update(situations(m, case))

    def check(self, m, case: Case) -> None:
        for k, residual in assert_invariants(m, case.debt, case.values, case.auth).items():
            self.worst[k] = max(self.worst.get(k, 0.0), residual)

    def report(self, name: str) -> None:
        largest = sorted(self.worst.items(), key=lambda x: -x[1])[:3]
        print(f"{name}: {self.projected} distinct projections, {len(self.refused)} refused; largest residuals "
              f"{', '.join(f'{k} {x:.2g}' for k, x in largest)}; {dict(self.reached.most_common())}")  # fmt: skip


COMMONLY = {"draw", "repayment", "revolver used up", "cash below the minimum", "funding gap", "revolver matures",
            "note re-issued", "note re-issued twice", "note repaid", "impairment", "repurchases cut",
            "disclosed purchases above the set's", "debt-service shortfall", "debt due at its maturity",
            "draws refinanced", "bank borrowings due"}  # fmt: skip
SYNTHETIC = COMMONLY | {"paper rolled over", "unbacked paper at the start"}
LOSSES = {"EBITDA zero or negative", "loss without a tax benefit", "loss with a tax benefit"}


@pytest.mark.parametrize("template", sorted(TEMPLATES))
def test_invariants_hold_over_a_scenario_template(template):
    tally = Tally()

    @SETTINGS
    @seeded(template)
    @given(cases(template))
    def run(case):
        m = case.project()
        tally.check(m, case)
        tally.add(case, m)
        if case.auth:
            check_explicit_set(m, case)
        if case.scale in BENCHMARK_SCALES:
            tally.check(case.project("average"), case)

    run()
    tally.report(template)
    assert tally.projected >= EXAMPLES
    expected = SYNTHETIC | (LOSSES if template == "bear" else set())
    assert set(tally.reached) >= expected, expected - set(tally.reached)


@pytest.mark.parametrize("template", sorted(TEMPLATES))
def test_invariants_hold_over_a_scenario_template_from_hersheys_position(template):
    tally, wider = Tally(), Counter()

    @SETTINGS
    @seeded(f"hsy-{template}")
    @given(hershey_cases(template))
    def run(case):
        m = project_or_refuse(case)
        if m is not None:
            tally.check(m, case)
        tally.add(case, m)
        for key in HERSHEY:  # the widened part of the range is searched too (AA1, D-060)
            wider[key] += max(case.values[key]) > COMMON[key][1] * case.scale

    run()
    tally.report(f"hsy {template}")
    assert tally.projected >= EXAMPLES
    expected = COMMONLY | (LOSSES if template == "bear" else set())
    assert set(tally.reached) >= expected, expected - set(tally.reached)
    assert all(wider[key] >= EXAMPLES // 4 for key in HERSHEY), wider


@pytest.mark.parametrize("scenario", sorted(TEMPLATES))
def test_each_h5_set_lies_inside_the_ranges_its_template_draws_from_hersheys_position(scenario):
    """Codex O1 (D-044) and AA2 (D-060): the template Hypothesis searches from Hershey's position covers the set
    Guohuan made for that scenario, driver by driver and year by year. A later edit outside these ranges fails here,
    and the template is widened and rerun (as for amortization, AA1)."""
    history = hershey()[0]
    scale = history.require("revenue", history.base_year) / 1_000
    aset = asm.load_toml(DRAFTS / f"hsy_{scenario}.toml")
    limits = ranges_of(scenario, "hershey") | BRIDGE | {"refinance_tenor_years": TENOR}
    outside = []
    for a in aset.assumptions:
        low, high = (x * scale for x in limits[a.key]) if asm.KEYS[a.key].unit == "usd_m" else limits[a.key]
        outside += [(a.key, t, v, (low, high)) for t, v in enumerate(a.values, start=1) if not low <= v <= high]
    assert set(limits) == set(asm.KEYS) and not outside, outside
    narrow = {a.key for a in aset.assumptions if a.key == "amortization" and max(a.values) > 6.0 * scale}
    assert narrow == {"amortization"}  # why HERSHEY widens it: COMMON's 0 to 6 per $1bn would leave it out


@pytest.mark.parametrize("basis", engine.INTEREST_BASES)
@pytest.mark.parametrize("scenario", sorted(TEMPLATES))
def test_each_h5_set_keeps_every_invariant_from_hersheys_position(scenario, basis):
    """G2 criterion 1 for the sets Guohuan made in H5 (D-059; Codex O1, D-044): each runs as a deterministic case on
    Hershey's position, with its repurchase bridge, through the independent checker, under the model's convention
    and the D-006 benchmark's. (The bear set fails the D-006 gate on amounts, L68; its invariants hold under both.)"""
    history, schedule, bridge = hershey()
    aset = asm.load_toml(DRAFTS / f"hsy_{scenario}.toml")
    m = engine.project(history, aset, schedule, interest_basis=basis, authorization=bridge)
    values = {a.key: list(a.values) for a in aset.assumptions}
    assert assert_invariants(m, schedule, values, bridge)  # every compared sum, within VALIDATION §3
    assert m.buybacks.loc["program_cut"].max() == 0.0  # an explicit set is never cut, only refused (L5)


def test_any_admissible_set_keeps_every_invariant_or_is_refused_as_predicted():
    tally = Tally()

    @SETTINGS
    @seeded("admissible")
    @given(admissible())
    def run(case):
        m = project_or_refuse(case)
        if m is not None:
            tally.check(m, case)
        tally.add(case, m)

    run()
    tally.report("admissible")
    assert tally.projected + len(tally.refused) >= EXAMPLES
    assert min(tally.projected, len(tally.refused)) >= EXAMPLES / 5
    assert set(tally.reached) >= LOSSES | {"draw", "repayment", "funding gap", "revolver matures", "draws refinanced"}


def test_a_subtotal_tiny_next_to_revenue_is_held_to_the_years_largest_amount():
    """Found by a 20,000-example search (D-044, O12, L58): revenue triples for ten years to $29.5 quadrillion at a
    gross margin of 5e-7. Gross profit then differs from revenue plus COGS by $1.06, less than one floating-point
    step of revenue ($3.81): the arithmetic is right, so the tolerance takes its relative part on the year's
    largest amount; on the two compared values alone it fails."""
    years = 10
    values = {k: [0.0] * years for k in BASE_ITEMS} | {"refinance_tenor_years": [1.0] * years}
    values |= {"revenue_growth": [2.0] * years, "gross_margin": [5.290706431834156e-07] * years,
               "dividend_growth": [-1.0] * years}  # fmt: skip
    values |= {k: [-500_000.0] * years for k in ("restructuring", "other_operating", "other_nonoperating")}
    note = Tranche("t0", 200_000.0, 0.0, date(2025, 1, 1))
    d = DebtSchedule(BASE_DATE, "synthetic", (note,), 0.0, 0.0, 0.0, 25_000.0, 0.0, None)
    opening = {"cash": 0.0, "total_current_assets": 160.0, "total_assets": 850.0, "short_term_debt": 0.0,
               "total_current_liabilities": 200.0, "total_liabilities": 550.0, "total_equity": 300.0,
               "total_liabilities_and_equity": 850.0}  # fmt: skip
    case = Case("synthetic", opening, values, d, None, 500.0)
    m = case.project()
    assert_invariants(m, case.debt, case.values, case.auth)
    i = m.income_statement[m.years[-1]]
    parts = i["revenue"] + i["cogs"]
    assert tolerance(i["gross_profit"], parts) < abs(i["gross_profit"] - parts) < math.ulp(i["revenue"])


def test_a_refinanced_draw_of_a_million_or_less_is_issued_as_a_note():
    """A boundary the one-off mutation run left untested (D-044, O6): $0.8m of draws at the revolver's maturity,
    all refinanced."""
    values = {k: [v] * HORIZON for k, v in BASE_ITEMS.items()} | {"revolver_refinance_share": [1.0] * HORIZON}
    d = DebtSchedule(BASE_DATE, "synthetic", (), 0.0, 0.0, 0.8, 250.0, 400.0, date(2025, 6, 30))  # notes held flat
    case = synthetic(values, 100.0, d, None, 1.0)
    m = case.project()
    assert_invariants(m, case.debt, case.values, case.auth)
    refi = m.debt[m.debt.instrument_id == "revolver/refi"].set_index("fiscal_year")
    assert refi.loc[2025, "issued"] == 0.8


# The suite can fail. First, every number the model publishes is held by an invariant: moving any single one by
# $1,000 is noticed. Second, the search finds bugs planted in the engine.
def eventful() -> Case:
    """One case in which everything happens: notes mature and are re-issued (one twice), draws, paper and bank
    borrowings are outstanding, the revolver matures on a leap day, every charge is taken, the bridge cuts."""
    years = HORIZON
    values = {k: [v] * years for k, v in BASE_ITEMS.items()}
    values |= {k: [4.0] * years for k in IMPAIRMENTS} | {k: [0.5] * years for k in SHARES}
    values |= {"refinance_tenor_years": [2.0] * years, "min_cash": [90.0] * years, "buybacks_offset": [5.0] * years,
               "gross_margin": [0.35, 0.48, 0.25, 0.12, 0.45], "loss_tax_benefit_rate": [0.1] * years}  # fmt: skip
    notes = (Tranche("t1", 150.0, 0.05, date(2025, 7, 2)), Tranche("t2", 220.0, 0.04, date(2029, 3, 15)))
    d = DebtSchedule(BASE_DATE, "synthetic", notes, 30.0, 25.0, 40.0, 250.0, 30.0, date(2028, 2, 29))
    program = Program("2023-01", 100.0, 0.0, None, 1, "10-K")
    auth = Authorization(CIK, BASE_DATE, "10-K", (program,), (), {}, {}, {}, "", NO_ROWS)
    return synthetic(values, 100.0, d, auth, 1.0)


def test_the_eventful_case_is_eventful():
    case = eventful()
    m = case.project()
    assert_invariants(m, case.debt, case.values, case.auth)
    assert situations(m, case) >= {"draw", "repayment", "revolver matures", "debt due at its maturity", "impairment",
                                   "draws refinanced", "paper rolled over", "bank borrowings due", "repurchases cut",
                                   "note re-issued twice", "note repaid"}  # fmt: skip


@pytest.mark.parametrize("basis", engine.INTEREST_BASES)
@pytest.mark.parametrize("table", ["balance_sheet", "income_statement", "cash_flow", "valve", "debt"])
def test_every_published_number_is_held_by_an_invariant(table, basis):
    case = eventful()
    m = case.project(basis)
    frame = getattr(m, table)
    columns = [c for c in frame.columns if c not in ("instrument_id", "fiscal_year", "maturity")]
    unheld = []
    for column in columns:
        for row in frame.index:
            moved = frame.copy()
            moved.loc[row, column] += 0.001
            if not case.broken(replace(m, **{table: moved})):
                unheld.append((row, column))
    assert len(columns) * len(frame) > 50 and not unheld, unheld


def settling(change: Callable[[dict], dict]):
    """`_settle` run on changed inputs."""
    settle = engine._settle
    return lambda c, *interest: settle(c | change(c), *interest)


def settled(change: Callable[[dict], dict]):
    """`_settle` with its results changed."""
    settle = engine._settle
    return lambda c, *interest: (s := settle(c, *interest)) | change(s)


@dataclass(frozen=True)
class Bug:
    """A function to replace, what replaces it, the invariant that must break, and where to search."""

    owner: object
    function: str
    replacement: Callable[[], Callable]
    breaks: str
    basis: str = "opening"
    search: Callable[[], st.SearchStrategy[Case]] = lambda: cases("bear", (1.0,))


BUGS = {
    "the revolver lends after its maturity": Bug(
        DebtSchedule, "capacity_at", lambda: lambda self, close: self.capacity, "capacity"
    ),
    "a draw ignores the commitment": Bug(
        engine, "_settle", lambda: settling(lambda c: {"available": float("inf")}), "draw_within_commitment"
    ),
    "nothing falls due at the revolver's maturity": Bug(
        DebtSchedule, "expires_within", lambda: lambda self, start, end: False, "due_at_expiry"
    ),
    "the minimum cash is ignored": Bug(
        engine, "_settle", lambda: settling(lambda c: {"min_cash": 0.0}), "shortfall_only_without_capacity"
    ),
    "every loss earns a tax benefit": Bug(
        engine, "_settle", lambda: settling(lambda c: {"loss_tax_rate": c["tax_rate"]}), "income_tax"
    ),
    "impairments are not added back": Bug(
        engine, "_settle", lambda: settling(lambda c: {"impairment": 0.0}), "ni_to_cfo"
    ),
    "closing cash is $1,000 too high": Bug(
        engine, "_settle", lambda: settled(lambda s: {"cash": s["cash"] + 0.001}), "cash_rollforward"
    ),
    "the benchmark keeps the opening-balance interest": Bug(
        engine, "_average_balance", lambda: lambda c, short, cash, first, year: first, "cash_interest", "average"
    ),
    "repurchases do not use up the authorization": Bug(
        authorization, "_use", lambda: lambda balance, names, amount: None, "authorization"
    ),
    "charges take a balance below zero": Bug(
        engine, "tolerance", lambda: lambda *values: float("inf"), "no_negative_asset", search=admissible
    ),
}


@pytest.mark.parametrize("name", BUGS)
def test_the_search_finds_a_planted_bug(name, monkeypatch):
    bug = BUGS[name]
    monkeypatch.setattr(bug.owner, bug.function, bug.replacement())
    quick = settings(max_examples=200, database=None, deadline=None, phases=[Phase.generate],
                     suppress_health_check=list(HealthCheck))  # fmt: skip
    find(bug.search(), lambda case: bug.breaks in case.broken(case.project(bug.basis)), settings=quick,
         random=random.Random(name))  # fmt: skip


# A limit the suite found, in the benchmark only (L57). One year of a very large company, in $ millions.
UNSETTLED = {"cash_open": 151363.0, "operating_income": -6232.0, "other_nonoperating": -2065.0, "tax_rate": 0.37,
             "interest_notes": 544.0, "interest_short_scheduled": 380.0, "impairment": 6000.0, "stock_comp": 1100.0,
             "wc": 48000.0, "issued": 92000.0, "repaid": 80000.0, "bank_due": 19000.0, "dividends": 26000.0,
             "buybacks": 138000.0, "min_cash": 41494.0, "available": 68000.0}  # fmt: skip


def _unsettled():
    others = ("loss_tax_rate", "depreciation", "amortization", "cfi", "due_at_expiry", "revolver_mid")
    year, cash_rate = dict.fromkeys(others, 0.0) | UNSETTLED, 0.115
    return year, cash_rate, engine._settle(year, year["interest_short_scheduled"], cash_rate * year["cash_open"])


def test_the_average_balance_benchmark_settles_a_solve_that_flips_within_rounding():
    """L57 (D-044, O9): for a very large company one floating-point step of the interest can exceed the fixed
    point's 1e-12 $m stop rule, so the solve flips between two neighbouring values for all its passes. Under
    Guohuan's decision O9 B (D-056) it is settled when its last move is within 4 units in the last place of the
    largest of its own amounts; before, it was refused and the D-006 gate showed the conclusions uncompared."""
    year, cash_rate, first = _unsettled()
    s = engine._average_balance(year, 0.0, cash_rate, first, 2025)
    cash = cash_rate * (year["cash_open"] + s["cash"]) / 2
    assert 1e-12 < abs(cash - s["interest_cash"]) <= 4 * math.ulp(year["cash_open"])  # a flip, not a 1e-12 settle


def test_the_rounding_allowance_alone_settles_the_flip(monkeypatch):
    # Without the allowance the same solve is refused as before O9: nothing else changed.
    year, cash_rate, first = _unsettled()
    monkeypatch.setattr(engine, "ROUNDING_ULPS", 0)
    with pytest.raises(ValueError, match="did not converge in 100 passes"):
        engine._average_balance(year, 0.0, cash_rate, first, 2025)
