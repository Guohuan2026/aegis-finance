"""The reverse DCF's root finder (M3 increment 7, slice 7b; D-100): known answers on synthetic functions, no data."""

from __future__ import annotations

import itertools
import math

import pytest

from aegis.valuation import solver as sv


def refuse_between(lo, hi, g):
    def f(x):
        if lo <= x <= hi:
            raise ValueError(f"refused at {x}")
        return g(x)

    return f


def test_the_bounds_step_and_tolerance_are_d098():
    assert (sv.LOW, sv.HIGH, sv.STEP, sv.TOL) == (-0.10, 0.10, 0.005, 0.000001)
    points = sv.grid(sv.LOW, sv.HIGH, sv.STEP)
    assert len(points) == 41 and points[0] == -0.10 and points[-1] == 0.10 and points[20] == 0.0
    assert all(math.isclose(b - a, 0.005, abs_tol=1e-12) for a, b in itertools.pairwise(points))


@pytest.mark.parametrize("root", [0.0321, -0.0987, 0.0003, -0.0049999])
def test_one_root_is_found_to_the_tolerance(root):
    for f in (lambda x: x - root, lambda x: 3 * (root - x), lambda x: math.exp(x) - math.exp(root)):
        s = sv.solve(f)
        assert s.status == sv.SOLVED and s.complete and len(s.roots) == 1
        r = s.roots[0]
        assert abs(r.x - root) <= sv.TOL / 2 and r.low <= root <= r.high and r.high - r.low <= sv.TOL
        assert r.residual == f(r.x)
    assert sv.solve(lambda x: x - 0.0321).trials == 41 + 13 + 1  # the scan, 13 halvings of 0.005 to 1e-6, the estimate


def test_no_root_and_two_roots():
    s = sv.solve(lambda x: x * x + 0.01)  # its smallest value, 0.01, is checked for a touch and stays above ftol
    assert (s.status, s.roots, s.complete) == (sv.NO_SOLUTION, (), True) and s.trials > 41
    assert sv.solve(lambda x: x + 0.2).trials == 41  # no dip, no touch search
    s = sv.solve(lambda x: (x - 0.0123) * (x + 0.0456))
    assert s.status == sv.MULTIPLE and [round(r.x, 5) for r in s.roots] == [-0.0456, 0.0123]
    s = sv.solve(lambda x: math.sin(100 * x))  # roots every pi/100, three of them exactly on no grid point but 0
    assert s.status == sv.MULTIPLE and [round(r.x, 5) for r in s.roots] == [
        round(k * math.pi / 100, 5) for k in (-3, -2, -1, 0, 1, 2, 3)
    ]
    assert sv.solve(lambda x: x - 0.2).status == sv.NO_SOLUTION  # outside the bounds


@pytest.mark.parametrize("root", [-0.10, 0.10, 0.0, 0.025])
def test_a_root_on_a_grid_point_or_a_bound_is_exact_and_counted_once(root):
    s = sv.solve(lambda x: x - root)
    assert s.status == sv.SOLVED and s.roots == (sv.Root(root, root, root, 0.0),)


def test_bisection_landing_exactly_on_the_root():
    s = sv.solve(lambda x: x - 0.0025)  # the first midpoint of [0, 0.005]
    assert s.roots == (sv.Root(0.0025, 0.0025, 0.0025, 0.0),) and s.trials == 42


def test_a_refused_trial_is_a_gap_never_bridged():
    s = sv.solve(refuse_between(0.02, 0.03, lambda x: x - 0.025))  # the only root lies inside the gap
    assert s.status == sv.NO_SOLUTION and not s.complete and s.unresolved == ()
    assert [g.x for g in s.gaps] == [0.02, 0.025, 0.03] and s.gaps[0].reason == "refused at 0.02"
    s = sv.solve(refuse_between(0.05, 0.06, lambda x: x - 0.0111))  # a gap elsewhere: the root is still found
    assert s.status == sv.SOLVED and not s.complete and round(s.roots[0].x, 5) == 0.0111


def test_a_bracket_that_meets_a_refusal_or_a_jump_is_unresolved():
    s = sv.solve(refuse_between(0.0121, 0.0124, lambda x: x - 0.0123))
    assert s.status == sv.NO_SOLUTION and s.gaps == () and len(s.unresolved) == 1 and not s.complete
    u = s.unresolved[0]
    assert (u.low, u.high) == (0.01, 0.015) and "a trial inside the bracket was refused" in u.reason
    s = sv.solve(lambda x: 1 / (x - 0.0012))  # a pole: the sign changes without a root
    assert s.status == sv.NO_SOLUTION and [(u.low, u.high) for u in s.unresolved] == [(0.0, 0.005)]
    assert "by a jump, not through zero" in s.unresolved[0].reason
    s = sv.solve(lambda x: math.copysign(1.0, x - 0.0012))  # a step: the residual never shrinks
    assert s.status == sv.NO_SOLUTION and len(s.unresolved) == 1 and s.roots == ()


def test_a_touching_root_between_grid_points_is_found_by_the_touch_check():
    s = sv.solve(lambda x: 1000 * (x - 0.0123) ** 2)  # Codex TT3 amend (D-115): no sign change, yet a root
    assert s.status == sv.SOLVED and s.roots[0].kind == sv.TOUCH and abs(s.roots[0].x - 0.0123) < 1e-5
    assert abs(s.roots[0].residual) <= sv.FTOL and s.roots[0].high - s.roots[0].low <= sv.TOL
    assert sv.solve(lambda x: (x - 0.01) ** 2).roots[0].kind == sv.CROSS  # on a grid point it is exact
    s = sv.solve(lambda x: -1000 * (x + 0.0371) ** 2 - 0.001)  # a dip from below that reaches within ftol
    assert s.status == sv.SOLVED and s.roots[0].kind == sv.TOUCH and abs(s.roots[0].x + 0.0371) < 1e-5
    s = sv.solve(lambda x: 1000 * (x - 0.0123) ** 2 + 0.01)  # comes close but stays above ftol: no root
    assert (s.status, s.unresolved) == (sv.NO_SOLUTION, ())
    s = sv.solve(lambda x: 1000 * (x - 0.0123) ** 2 + 0.01, ftol=0.02)  # within a looser ftol: a touch
    assert s.status == sv.SOLVED and s.roots[0].kind == sv.TOUCH


def test_two_crossings_inside_one_step_are_both_found():
    s = sv.solve(lambda x: (x - 0.0121) * (x - 0.0139))  # both between the grid points 0.010 and 0.015
    assert s.status == sv.MULTIPLE and [round(r.x, 5) for r in s.roots] == [0.0121, 0.0139]
    assert all(r.kind == sv.CROSS and r.high - r.low <= sv.TOL for r in s.roots)


def test_a_refused_trial_during_the_touch_check_is_unresolved():
    def f(x):
        if 0.0101 < x < 0.0149:  # the dip is at the grid point 0.010, so its neighbours bound the search
            raise ValueError("refused")
        return 1000 * (x - 0.0123) ** 2

    s = sv.solve(f)
    assert s.status == sv.NO_SOLUTION and not s.complete
    assert [(u.low, u.high) for u in s.unresolved] == [(0.005, 0.015)] and "checking for a touch" in s.unresolved[
        0
    ].reason
    with pytest.raises(ValueError, match="touch tolerance"):
        sv.solve(lambda x: x, ftol=-1.0)


@pytest.mark.parametrize(("args", "message"), [
    ((-0.1, -0.1, 0.005, 1e-6), "low < high"),
    ((0.1, -0.1, 0.005, 1e-6), "low < high"),
    ((-0.1, 0.1, 0.0, 1e-6), "positive step"),
    ((-0.1, math.inf, 0.005, 1e-6), "finite"),
    ((-0.1, 0.1, 0.03, 1e-6), "does not divide"),
    ((-0.1, 0.1, 0.005, 0.0), "tolerance must be positive"),
    ((-0.1, 0.1, 0.005, 0.005), "smaller than the step"),
    ((-0.1, 0.1, 0.005, math.nan), "tolerance must be positive"),
])  # fmt: skip
def test_bad_bounds_are_refused(args, message):
    with pytest.raises(ValueError, match=message):
        sv.solve(lambda x: x, *args)


def test_a_non_finite_trial_is_an_error_not_a_gap():
    with pytest.raises(ValueError, match="must return a finite number or refuse"):
        sv.solve(lambda x: math.nan)
    with pytest.raises(ZeroDivisionError):  # only ValueError is a refusal; other errors are bugs and propagate
        sv.solve(lambda x: 1 / 0)


@pytest.mark.parametrize("root", [0.0100001, 0.0149999, -0.0000004])
def test_a_root_next_to_a_grid_point_is_not_mistaken_for_a_jump(root):
    for f in (lambda x: x - root, lambda x: math.tanh(400 * (x - root))):  # a steep but continuous crossing
        s = sv.solve(f)
        assert s.status == sv.SOLVED and s.unresolved == () and abs(s.roots[0].x - root) <= sv.TOL / 2


def test_a_refused_estimate_is_unresolved():
    estimate = sv.solve(lambda x: x - 0.0123).roots[0].x

    def f(x):
        if x == estimate:
            raise ValueError("refused here")
        return x - 0.0123

    s = sv.solve(f)
    assert (
        s.roots == ()
        and s.gaps == ()
        and [u.reason for u in s.unresolved] == [f"the estimate {estimate} was refused: refused here"]
    )
