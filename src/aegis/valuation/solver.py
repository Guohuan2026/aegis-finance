"""The reverse DCF's root finder (M3 increment 7, slice 7b; D-100).

`solve(f, low, high, step, tol)` finds every x in [low, high] where f(x) = 0, for the reverse DCF of slice 7c (f is the
value per share at a sustained driver shift x minus the dated close). It knows nothing about valuation and reads no
data:

1. Scan: evaluate f at every grid point low, low + step, ..., high (computed as low + i * step, so no drift).
2. Bracket: a grid point where f is exactly 0 is a root; two neighbouring points with strictly opposite signs bracket
   one.
3. Refine: bisect each bracket until it is no wider than tol; the root is the middle of the last bracket, so it is
   within tol / 2 of a true root.

A trial f refuses (it raises ValueError, as the valuation does for growth at or above WACC or a driver out of range)
is a gap: it is reported with its reason, never clipped or skipped over, and no bracket spans it. A bracket whose
bisection meets a refused trial, or whose sign change is a jump rather than a root (the residual at the end is more
than ten times the scan bracket's average slope times tol, where a continuous crossing leaves at most about half
that), is reported as unresolved, not as a root.

The status counts roots only: solved (one), no_solution (none) or multiple_solutions (more than one, every root
listed). `complete` is False when any gap or unresolved bracket exists, because a root could hide there; the caller
must say so.

4. Touch (Codex TT3 amend, D-115): at each interior grid point where |f| is a local minimum and its two neighbours
   have the same sign, a golden-section search for the smallest |f| between the neighbours runs to tol. If it meets
   a trial of the other sign, f crosses zero twice there and each crossing is bisected as in 3; if the smallest |f|
   is within ftol (in f's own units), that point is a root of kind "touch"; otherwise f comes close but does not
   reach zero, and nothing is reported. A refused trial makes the interval unresolved. The search assumes one dip
   between neighbours; a more complicated shape can still hide a root (L100).
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable
from dataclasses import dataclass

LOW, HIGH, STEP, TOL = -0.10, 0.10, 0.005, 0.000001  # D-098 TT3 A: -10 to +10 points every 0.5, roots to 0.0001 point
FTOL = 0.005  # a touch counts as a root when |f| reaches this, in f's units (the reverse DCF: half a cent a share)
GOLDEN = (math.sqrt(5) - 1) / 2
CROSS, TOUCH = "crossing", "touch"
JUMP = 10  # a residual over ten times what the scan bracket's average slope allows over tol is a jump
SOLVED, NO_SOLUTION, MULTIPLE = "solved", "no_solution", "multiple_solutions"


@dataclass(frozen=True)
class Root:
    x: float  # the estimate: the middle of the last bracket, or the grid point where f is exactly 0
    low: float
    high: float  # the last bracket; low == high == x for an exact grid root
    residual: float  # f(x)
    kind: str = CROSS  # crossing: f changes sign; touch: f reaches zero without changing sign (D-115)


@dataclass(frozen=True)
class Gap:
    x: float
    reason: str


@dataclass(frozen=True)
class Unresolved:
    low: float
    high: float  # the scan bracket
    reason: str


@dataclass(frozen=True)
class Solution:
    status: str
    roots: tuple[Root, ...]
    gaps: tuple[Gap, ...]
    unresolved: tuple[Unresolved, ...]
    trials: int  # every evaluation of f, scan and bisection

    @property
    def complete(self) -> bool:
        return not self.gaps and not self.unresolved


def grid(low: float, high: float, step: float) -> tuple[float, ...]:
    if not (math.isfinite(low) and math.isfinite(high) and math.isfinite(step)) or step <= 0 or high <= low:
        raise ValueError(f"bounds must be finite with low < high and a positive step (got {low}, {high}, {step})")
    n = (high - low) / step
    if abs(n - round(n)) > 1e-9:
        raise ValueError(f"the step {step} does not divide {low} to {high} evenly")
    return tuple(round(low + i * step, 12) for i in range(round(n) + 1))


def _bisect(call, a: float, fa: float, b: float, fb: float, tol: float) -> Root | Unresolved:
    """Refine the bracket [a, b], where fa and fb have strictly opposite signs (step 3)."""
    lo, hi = a, b  # f keeps fa's sign at lo throughout
    while hi - lo > tol:
        mid = (lo + hi) / 2
        fm = call(mid)
        if isinstance(fm, Gap):
            return Unresolved(a, b, f"a trial inside the bracket was refused at {mid}: {fm.reason}")
        if fm == 0:
            return Root(mid, mid, mid, 0.0)
        if fa * fm < 0:
            hi = mid
        else:
            lo = mid
    mid = (lo + hi) / 2
    fm = call(mid)
    if isinstance(fm, Gap):
        return Unresolved(a, b, f"the estimate {mid} was refused: {fm.reason}")
    if abs(fm) > JUMP * tol * abs(fb - fa) / (b - a):
        return Unresolved(a, b, f"the sign changes by a jump, not through zero (residual {fm})")
    return Root(mid, lo, hi, fm)


def _touch(call, a: float, fa: float, c: float, fc: float, tol: float, ftol: float) -> list[Root | Unresolved]:
    """Step 4 between the neighbours a and c of a local minimum of |f| (fa and fc have the same sign)."""
    lo, hi = a, c
    x1, x2 = hi - GOLDEN * (hi - lo), lo + GOLDEN * (hi - lo)
    f1, f2 = call(x1), call(x2)
    best: tuple[float, float] | None = None
    while True:
        for x, y in ((x1, f1), (x2, f2)):
            if isinstance(y, Gap):
                return [Unresolved(a, c, f"a trial was refused at {x} while checking for a touch: {y.reason}")]
            if y == 0:
                return [Root(x, x, x, 0.0, TOUCH)]
            if y * fa < 0:  # f crosses zero twice between the neighbours
                return [_bisect(call, a, fa, x, y, tol), _bisect(call, x, y, c, fc, tol)]
            if best is None or abs(y) < abs(best[1]):
                best = (x, y)
        if hi - lo <= tol:
            break
        if abs(f1) < abs(f2):
            hi, x2, f2 = x2, x1, f1
            x1 = hi - GOLDEN * (hi - lo)
            f1 = call(x1)
        else:
            lo, x1, f1 = x1, x2, f2
            x2 = lo + GOLDEN * (hi - lo)
            f2 = call(x2)
    assert best is not None
    return [Root(best[0], lo, hi, best[1], TOUCH)] if abs(best[1]) <= ftol else []


def solve(f: Callable[[float], float], low: float = LOW, high: float = HIGH, step: float = STEP,
          tol: float = TOL, ftol: float = FTOL) -> Solution:  # fmt: skip
    points = grid(low, high, step)
    if not (math.isfinite(tol) and 0 < tol < step):
        raise ValueError(f"the tolerance must be positive and smaller than the step (got {tol})")
    if not (math.isfinite(ftol) and ftol >= 0):
        raise ValueError(f"the touch tolerance must be zero or more (got {ftol})")
    trials = 0

    def call(x: float) -> float | Gap:
        nonlocal trials
        trials += 1
        try:
            y = f(x)
        except ValueError as exc:
            return Gap(x, str(exc))
        if not math.isfinite(y):
            raise ValueError(f"f({x}) is {y}: a trial must return a finite number or refuse")
        return y

    values = [call(x) for x in points]
    gaps = [v for v in values if isinstance(v, Gap)]
    found: list[Root | Unresolved] = []
    for x, y in zip(points, values, strict=True):
        if not isinstance(y, Gap) and y == 0:
            found.append(Root(x, x, x, 0.0))
    for (a, fa), (b, fb) in itertools.pairwise(zip(points, values, strict=True)):
        if not isinstance(fa, Gap) and not isinstance(fb, Gap) and fa * fb < 0:
            found.append(_bisect(call, a, fa, b, fb, tol))
    pairs = list(zip(points, values, strict=True))
    for (a, fa), (_, fb), (c, fc) in zip(pairs, pairs[1:], pairs[2:], strict=False):
        if any(isinstance(v, Gap) for v in (fa, fb, fc)) or not (fa * fb > 0 and fb * fc > 0):
            continue
        if abs(fb) <= abs(fa) and abs(fb) <= abs(fc) and (abs(fb) < abs(fa) or abs(fb) < abs(fc)):
            found.extend(_touch(call, a, fa, c, fc, tol, ftol))
    roots = sorted((r for r in found if isinstance(r, Root)), key=lambda r: r.x)
    unresolved = [r for r in found if isinstance(r, Unresolved)]
    status = NO_SOLUTION if not roots else SOLVED if len(roots) == 1 else MULTIPLE
    return Solution(status, tuple(roots), tuple(gaps), tuple(unresolved), trials)
