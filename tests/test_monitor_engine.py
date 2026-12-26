"""Slice 5b: the monitor's input QA, signal engine and the G4 count applied again (D-157); synthetic data only."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from aegis.monitor import engine as me
from aegis.monitor import rules as mr
from aegis.treasury import funding as tfu
from aegis.treasury import inputs as tin
from aegis.treasury import leverage as tle
from aegis.universe import rank
from tests.test_treasury_funding import M, val
from tests.test_treasury_leverage import Y23, Y24, Y25, three, year_of

RULES = mr.read_rules()
BY = {r.signal: r for r in RULES}
D = Decimal
EPS = D("0.0001")


def fig(value, proxy=False):
    if value is None:
        return tfu.Figure("x", None, why="not measured")
    return tfu.Figure("x", D(str(value)), source="test", proxy=proxy)


def snap(not_comparable=None, **given):
    """Keys like leverage__ratio__latest; every input a rule reads defaults to unavailable."""
    s = me.Snapshot(not_comparable=dict(not_comparable or {}))
    for key, value in given.items():
        tool, name, year = key.split("__")
        s.values[(tool, name.replace("p300", "+300bp"), year)] = value if isinstance(value, tfu.Figure) else fig(value)
    return s


def state(signal, s):
    return me.evaluate(BY[signal], s).state


# boundaries at equality and one unit either side (SSS5, TTT5)


@pytest.mark.parametrize(("latest", "expected"), [("1.5", "fired"), ("1.5001", "fired"), ("1.4999", "cleared")])
def test_s1_rise_of_half_a_turn(latest, expected):
    assert state("S1", snap(leverage__ratio__latest=latest, leverage__ratio__prior="1.0")) == expected


@pytest.mark.parametrize(("ebitda", "expected"), [(0, "fired"), (-1, "fired"), (1, "cleared")])
def test_s2_ebitda_zero_or_less(ebitda, expected):
    assert state("S2", snap(leverage__ebitda__latest=ebitda)) == expected


@pytest.mark.parametrize(
    ("base", "shocked", "expected"),
    [
        ("3.0", "2.0", "cleared"),  # both exactly at their thresholds: below_either does not fire at equality
        ("2.9999", "5", "fired"),  # base leg alone
        ("5", "1.9999", "fired"),  # shocked leg alone
        ("2.9999", None, "fired"),  # a known breach fires even with the other leg unknown
        (None, "1.5", "fired"),
        ("5", None, "unavailable"),  # one clear leg cannot clear the signal
        (None, "5", "unavailable"),
        (None, None, "unavailable"),
    ],
)
def test_s3_either_leg_fires_and_both_must_clear(base, shocked, expected):
    assert state("S3", snap(rates__cover_base__latest=base, rates__cover_p300__latest=shocked)) == expected


@pytest.mark.parametrize(
    ("need", "cash", "expected"),
    [
        (100, 100, "cleared"),  # zero shortfall does not fire
        (100, "99.9999", "fired"),
        (100, "100.0001", "cleared"),
        (0, None, "cleared"),  # no need: self-funded, cash not needed
        (-50, None, "cleared"),
        (100, None, "unavailable"),
        (None, 500, "unavailable"),
    ],
)
def test_s4_need_against_usable_cash(need, cash, expected):
    s = snap(funding__need_after_dividends__latest=need, funding__usable_cash__latest=cash)
    assert state("S4", s) == expected


@pytest.mark.parametrize(("fcf", "expected"), [(0, "cleared"), ("-0.0001", "fired"), ("0.0001", "cleared")])
def test_s5_negative_fcf_less_dividends(fcf, expected):
    assert state("S5", snap(leverage__fcf_less_dividends__latest=fcf)) == expected


@pytest.mark.parametrize(("latest", "expected"), [("45", "fired"), ("45.0001", "fired"), ("44.9999", "cleared")])
def test_s6_cash_cycle_up_15_days(latest, expected):
    assert state("S6", snap(funding__ccc__latest=latest, funding__ccc__prior="30")) == expected


@pytest.mark.parametrize(("latest", "expected"), [("900", "fired"), ("899.9999", "fired"), ("900.0001", "cleared")])
def test_s7_revenue_down_ten_percent_exactly(latest, expected):
    assert state("S7", snap(fx__revenue__latest=latest, fx__revenue__prior="1000")) == expected


def test_s7_needs_a_positive_prior_revenue():
    s = me.evaluate(BY["S7"], snap(fx__revenue__latest="5", fx__revenue__prior="0"))
    assert s.state == "unavailable" and "not positive" in s.why


# missing data and comparability


@pytest.mark.parametrize("signal", ["S1", "S6", "S7"])
def test_a_change_is_unavailable_without_both_years_or_on_a_break(signal):
    (latest, prior) = BY[signal].inputs
    key = lambda i: f"{i.tool}__{i.figure}__{i.year}"  # noqa: E731
    full = {key(latest): "1", key(prior): "1"}
    assert state(signal, snap(**full)) == "cleared"
    assert state(signal, snap(**{key(latest): "1"})) == "unavailable"
    broken = me.evaluate(BY[signal], snap(not_comparable={signal: "comparability break: x"}, **full))
    assert broken.state == "unavailable" and "break" in broken.why


def test_unavailable_inputs_name_their_reason_and_proxies_are_carried():
    s = me.evaluate(BY["S2"], snap())
    assert s.state == "unavailable" and "leverage ebitda (latest)" in s.why
    p = me.evaluate(BY["S5"], snap(leverage__fcf_less_dividends__latest=fig(-5, proxy=True)))
    assert p.state == "fired" and p.proxy


def pair(prior_end=Y24):
    """A latest 10-K and an earlier one whose own figures equal the latest 10-K's prior-year figures."""
    newest = three()[0]
    older = year_of(prior_end)
    older.values = [tin.Value(v.measure, 0, v.start, v.end, v.status, v.value, v.concept, v.decimals, v.caption,
                              v.detail) for v in newest.values if v.offset == -1]  # fmt: skip
    return newest, older


def test_snapshot_from_two_consistent_10ks_is_comparable_and_reads_the_slices():
    newest, older = pair()
    s = me.snapshot(newest, older)
    assert s.not_comparable == {}
    assert s.values[("leverage", "ebitda", "latest")].value == 120 * M
    assert s.values[("leverage", "ratio", "prior")].value == tle.year(older)["ratio"].value
    assert ("fx", "revenue", "prior") in s.values  # computed from the older 10-K (unavailable in this fixture)
    assert ("funding", "ccc", "prior") in s.values


def test_snapshot_flags_only_the_signal_whose_inputs_were_restated():
    newest, older = pair()
    older.values = [v for v in older.values if v.measure != "long_term_debt_noncurrent"]
    older.values.append(val("long_term_debt_noncurrent", 999))
    s = me.snapshot(newest, older)
    assert set(s.not_comparable) == {"S1"}  # a debt restatement never suppresses S6 or S7 (SSS4)
    older.values = [v for v in older.values if v.measure != "revenue"] + [val("revenue", 3000)]
    assert set(me.snapshot(newest, older).not_comparable) == {"S1", "S6", "S7"}


def test_rounding_is_not_a_break_but_one_unit_more_is():
    newest, older = pair()
    shown = newest.get("long_term_debt_noncurrent", -1).value

    def moved(by, decimals):
        return [tin.Value(v.measure, v.offset, v.start, v.end, v.status,
                          shown + by if v.measure == "long_term_debt_noncurrent" else v.value, v.concept,
                          decimals if v.measure == "long_term_debt_noncurrent" else v.decimals, v.caption, v.detail)
                for v in older.values]  # fmt: skip

    older.values = moved(400_000, -6)  # within half a million plus half a dollar
    assert "S1" not in me.snapshot(newest, older).not_comparable
    older.values = moved(500_001, -6)
    assert "S1" in me.snapshot(newest, older).not_comparable


def test_snapshot_without_a_prior_or_with_a_gap_is_not_comparable():
    newest = three()[0]
    assert set(me.snapshot(newest, None).not_comparable) == set(mr.COMPARE)
    _, far = pair(Y23)  # two years apart
    gap = me.snapshot(newest, far)
    assert set(gap.not_comparable) == set(mr.COMPARE) and "not consecutive" in gap.not_comparable["S7"]


def test_year_gap_bounds_are_inclusive():
    newest = three()[0]
    for days, ok in ((357, True), (371, True), (356, False), (372, False)):
        _, prior = pair(date.fromordinal(Y25.toordinal() - days))
        assert ("not consecutive" not in me.snapshot(newest, prior).not_comparable.get("S7", "")) is ok, days


# eligibility and the watchlist


def assessed(**signals):
    """Build a snapshot whose rules produce the given states."""
    s = snap(
        leverage__ratio__latest="1", leverage__ratio__prior="1", leverage__ebitda__latest="10",
        rates__cover_base__latest="9", rates__cover_p300__latest="9", funding__need_after_dividends__latest="-1",
        leverage__fcf_less_dividends__latest="1", funding__ccc__latest="1", funding__ccc__prior="1",
        fx__revenue__latest="100", fx__revenue__prior="100",
    )  # fmt: skip
    fire = {"S1": ("leverage", "ratio", "latest", "9"), "S2": ("leverage", "ebitda", "latest", "-1"),
            "S3": ("rates", "cover_base", "latest", "1"), "S4": ("funding", "need_after_dividends", "latest", "5"),
            "S5": ("leverage", "fcf_less_dividends", "latest", "-1"), "S6": ("funding", "ccc", "latest", "99"),
            "S7": ("fx", "revenue", "latest", "1")}  # fmt: skip
    for sig, want in signals.items():
        tool, name, year, value = fire[sig]
        if want == "fired":
            s.values[(tool, name, year)] = fig(value)
            if sig == "S4":
                s.values[("funding", "usable_cash", "latest")] = fig(0)
        else:
            for i in BY[sig].inputs:
                s.values.pop((i.tool, i.figure, i.year), None)
    return me.assess(RULES, s)


def test_watchlist_on_off_and_alone():
    assert assessed().watch == me.OFF
    assert assessed(S2="fired").watch == me.ON and assessed(S4="fired").watch == me.ON  # alone
    assert assessed(S5="fired").watch == me.OFF  # one dimension, not an anchor
    assert assessed(S1="fired", S6="fired").watch == me.ON  # two dimensions
    assert assessed(S2="fired", S7="fired").why == "S2, S7 fired"
    assert assessed(S4="fired", S5="fired").watch == me.ON


def test_indeterminate_when_unavailable_signals_could_change_a_negative():
    assert assessed(S1="fired", S6="unavailable").watch == me.INDETERMINATE
    assert assessed(S2="unavailable").watch == me.INDETERMINATE  # S2 alone would put it on
    assert assessed(S5="fired", S4="unavailable").watch == me.INDETERMINATE
    assert assessed(S7="unavailable").watch == me.OFF  # S7 alone could not put it on


def test_an_ineligible_issuer_is_not_assessed_never_off():
    a = assessed(S2="unavailable", S4="unavailable")
    assert a.watch == me.NOT_ASSESSED and not a.eligibility.eligible and "neither S2" in a.why
    one = assessed(S1="unavailable", S3="unavailable", S4="unavailable", S5="unavailable", S6="unavailable")
    assert one.watch == me.NOT_ASSESSED and "1 of 2" in one.why


# the count applied again


def ranked(n, groups=None):
    groups = groups or ["A", "B", "C", "D"]
    return [rank.Ranked(i + 1, "primary", rank.Candidate(1000 + i, f"I{i}", group=groups[i % len(groups)]))
            for i in range(n)]  # fmt: skip


def test_recount_drops_the_ineligible_and_stays_met():
    admitted = ranked(22)
    c = me.recount(admitted, {1000, 1001}, ["primary"])
    assert c.status == "met" and len(c.counted) == 20 and 1000 not in {r.candidate.cik for r in c.counted}


def test_recount_names_the_next_reserve_and_then_spends():
    admitted = ranked(21)
    c = me.recount(admitted, {1000, 1001}, ["primary", "reserve 1", "reserve 2", "reserve 3"])
    assert c.status == "release" and c.next_tier == "reserve 4" and "Guohuan" in c.message
    spent = me.recount(admitted, {1000, 1001}, ["primary", "reserve 1", "reserve 2", "reserve 3", "reserve 4"])
    assert spent.status == "spent" and "G4 fails" in spent.message


def test_the_cap_binds_after_a_drop():
    # 21 admitted: 7 in group A, 14 spread; n=21 allows 7 per group, n=20 only 6
    groups = ["A"] * 7 + [g for g in "BCDEFGH" for _ in range(2)]
    admitted = [rank.Ranked(i + 1, "primary", rank.Candidate(2000 + i, f"J{i}", group=g)) for i, g in enumerate(groups)]
    assert len(rank.counted(admitted)) == 21
    c = me.recount(admitted, {2007}, ["primary"])  # dropping a B issuer leaves 20 admitted, A now capped at 6
    assert c.status == "release" and c.next_tier == "reserve 1"
    assert len([r for r in admitted if r.candidate.cik != 2007]) == 20


# bounds: partial inputs establish breaches, never clearance (TTT1, TTT2)


def bounded(signal, keys, **given):
    s = snap(**given)
    s.bounds = {tuple(k.replace("p300", "+300bp").split("__")) for k in keys}
    return me.evaluate(BY[signal], s)


def test_a_partial_shocked_cover_can_fire_s3_but_never_clear_it():
    key = "rates__cover_p300__latest"
    assert bounded("S3", [key], rates__cover_base__latest="5", rates__cover_p300__latest="5").state == "unavailable"
    assert "only a bound" in bounded("S3", [key], rates__cover_base__latest="5", rates__cover_p300__latest="5").why
    assert bounded("S3", [key], rates__cover_base__latest="5", rates__cover_p300__latest="1.9").state == "fired"
    assert bounded("S3", [key], rates__cover_base__latest="2.5", rates__cover_p300__latest="5").state == "fired"


def test_a_lower_bound_need_cannot_clear_s4_even_at_or_below_zero():
    key = "funding__need_after_dividends__latest"
    for need, cash, expected in ((0, None, "unavailable"), (-5, None, "unavailable"), (100, 100, "unavailable"),
                                 (100, 50, "fired")):  # fmt: skip
        got = bounded("S4", [key], funding__need_after_dividends__latest=need, funding__usable_cash__latest=cash)
        assert got.state == expected, (need, cash)


def test_an_upper_bound_fcf_less_dividends_cannot_clear_s5():
    key = "leverage__fcf_less_dividends__latest"
    assert bounded("S5", [key], leverage__fcf_less_dividends__latest=10).state == "unavailable"
    assert bounded("S5", [key], leverage__fcf_less_dividends__latest=-10).state == "fired"


def test_the_snapshot_marks_its_bounds():
    newest, older = pair()
    s = me.snapshot(newest, older)
    assert ("rates", "cover_+300bp", "latest") in s.bounds and ("rates", "cover_+300bp", "prior") in s.bounds
    common_only = ("funding", "need_after_dividends", "latest") in s.bounds
    assert common_only == bool(s.values[("funding", "need_after_dividends", "latest")].proxy)
    assert ("leverage", "ebitda", "latest") not in s.bounds


def test_s3_therefore_never_clears_on_slice_4c_figures():
    newest, older = pair()
    assert me.evaluate(BY["S3"], me.snapshot(newest, older)).state in ("fired", "unavailable")


def test_funding_counts_once_for_s4_and_s5():
    a = assessed(S4="fired", S5="fired")
    assert a.watch == me.ON and len({x.dimension for x in a.signals if x.state == "fired"}) == 1
    assert assessed(S5="fired").watch == me.OFF


# point in time (RRR4)


def test_the_pair_is_chosen_among_filings_usable_at_the_as_of_close():
    from tests.test_treasury_inputs import TEN_KS, zip_for

    zips = [zip_for(k.accession) for k in TEN_KS]
    latest, prior = me.choose_pair(42, "X", zips, TEN_KS, date(2026, 11, 28))
    assert (latest.accession, prior.accession) == ("0000000042-26-000001", "0000000042-25-000001")
    # before the 2026 10-K was usable: the two older ones, and the later filing cannot change them
    early = me.choose_pair(42, "X", zips, TEN_KS, date(2026, 2, 17))
    assert (early[0].accession, early[1].accession) == ("0000000042-25-000001", "0000000042-24-000001")
    without_future = me.choose_pair(42, "X", zips[1:], TEN_KS, date(2026, 2, 17))
    assert [c.accession for c in without_future] == [c.accession for c in early]
    only = me.choose_pair(42, "X", zips[2:], TEN_KS, date(2026, 11, 28))
    assert only[0].accession == "0000000042-24-000001" and only[1] is None


def test_a_proxy_for_debt_due_makes_the_need_a_bound():
    from tests.test_treasury_funding import extract

    got = extract(
        val("debt_current", 120),
        drop=(("short_term_borrowings", 0), ("maturity_year_1", 0), ("current_long_term_debt", 0)),
    )
    f = tfu.funding(got)
    assert f["debt_due_12m"].proxy and f["need_after_dividends"].proxy  # carried since D-218 (open issue 13)
    assert ("funding", "need_after_dividends", "latest") in me.snapshot(got, None).bounds
    plain = me.snapshot(extract(), None)
    assert not plain.values[("funding", "need_after_dividends", "latest")].proxy
    assert ("funding", "need_after_dividends", "latest") not in plain.bounds
