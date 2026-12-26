"""M2 invariants over generated assumption sets (E3), recomputed from the output statements.

Seeded standard-library property tests, written before Hypothesis was installed (H10, done 2026-12-01):
1,000 generated sets per scenario template, each projected five years. Decision J8 (D-039): G2 counts
only the Hypothesis suite (test_model_hypothesis.py), so these are fast regression tests, not gate
evidence. The recomputation and the templates are shared with that suite (model_invariants.py).
"""

import random
from datetime import date, timedelta

import pytest
from model_invariants import (
    ASSETS,
    COMMON,
    HORIZON,
    IMPAIRMENTS,
    LIABILITIES,
    SHARES,
    TEMPLATES,
    TIERS,
    assert_invariants,
    close,
)
from model_support import BASE_DATE, BS_2024, assumption_set, direct_history, synthetic_history

from aegis.model import engine
from aegis.model.schedules import DebtSchedule, Tranche

EXAMPLES = 1_000


def generate(rng: random.Random, template: str):
    """A random assumption set, opening short-term debt (three tiers) and debt schedule."""
    ranges = COMMON | TEMPLATES[template]
    values = {k: [rng.uniform(lo, hi) for _ in range(HORIZON)] for k, (lo, hi) in ranges.items()}
    values["refinance_tenor_years"] = float(rng.randint(1, 12))
    if rng.random() < 0.2:  # exact boundaries
        values |= {k: [rng.choice((0.0, 1.0))] * HORIZON for k in SHARES}
        values["min_cash"] = [0.0] * HORIZON
    if rng.random() < 0.5:  # most years carry no impairment
        values |= {k: [0.0] * HORIZON for k in IMPAIRMENTS}
    if rng.random() < 0.3:  # the default: no tax benefit in a loss year (J7)
        values["loss_tax_benefit_rate"] = [0.0] * HORIZON
    opening = {k: rng.choice((0.0, rng.uniform(0, high))) for k, high in zip(TIERS, (150, 100, 100), strict=True)}
    other = rng.uniform(-10, 30)
    split = sorted(rng.uniform(0, 400 - other) for _ in range(rng.randint(0, 3)))
    principals = [b - a for a, b in zip([0.0, *split], [*split, 400 - other], strict=True)]
    tranches = tuple(
        Tranche(f"t{i}", p, rng.uniform(0, 0.09), BASE_DATE + timedelta(days=rng.randint(1, 3000)))
        for i, p in enumerate(principals)
    )
    capacity = rng.choice((0.0, rng.uniform(0, 500)))
    opening["revolver"] = min(opening["revolver"], capacity)  # O8 B (D-056): never above its own commitment
    short = sum(opening.values())
    expiry = rng.choice((None, BASE_DATE + timedelta(days=rng.randint(1, 2200))))  # often inside the horizon
    bs = {"short_term_debt": short, "total_current_liabilities": 200 + short, "total_liabilities": 550 + short,
          "total_equity": 400 - short}  # fmt: skip
    return values, bs, DebtSchedule(BASE_DATE, "synthetic", tranches, opening["cp"], opening["bank"],
                                    opening["revolver"], capacity, other, expiry)  # fmt: skip


@pytest.mark.parametrize("template", sorted(TEMPLATES))
def test_invariants_hold_over_generated_sets(template):
    rng = random.Random(f"aegis-m2-{template}")
    largest = 0.0
    paths = set()
    for _ in range(EXAMPLES):
        values, bs, debt = generate(rng, template)
        m = engine.project(direct_history(bs), assumption_set(horizon=HORIZON, **values), debt)
        largest = max(largest, *assert_invariants(m, debt, values).values())
        draws, gaps = m.valve.loc["draw"].tolist(), m.valve.loc["funding_gap"].tolist()
        repays = m.valve.loc["repay_revolver"].tolist()
        paths |= {"draw" if d > 0 else "repay" if r > 0 else "none" for d, r in zip(draws, repays, strict=True)}
        paths |= {"gap"} if max(gaps) > 0 else set()
        paths |= {"expired"} if debt.capacity > 0 and min(m.valve.loc["capacity"]) == 0 else set()
        paths |= {"due at expiry"} if max(m.valve.loc["due_at_expiry"]) > 0 else set()
        paths |= {"shortfall"} if max(m.valve.loc["debt_service_shortfall"]) > 0 else set()
        paths |= {"bank due"} if max(m.valve.loc["bank_due"]) > 0 else set()
        paths |= {"refinanced draws"} if (m.debt.instrument_id == "revolver/refi").any() else set()
        for t, year in enumerate(m.years):  # J7: no tax benefit in a loss year unless the set assumes one
            if m.income_statement.loc["pretax_income", year] < 0:
                paths.add("loss, benefit" if values["loss_tax_benefit_rate"][t] > 0 else "loss, no benefit")
    assert largest < 1e-9  # far inside the 1e-6 ($1) tolerance
    # Both directions, a revolver ending mid-horizon with debt due that day, refinanced draws, bank
    # borrowings falling due, a debt-service shortfall.
    assert {"draw", "repay", "expired", "due at expiry", "refinanced draws", "bank due", "shortfall"} <= paths
    if template == "bear":
        assert {"gap", "loss, benefit", "loss, no benefit"} <= paths


@pytest.mark.parametrize("template", sorted(TEMPLATES))
def test_the_average_balance_benchmark_keeps_every_invariant(template):
    """D-006 benchmark: the same accounting holds, and the interest is a true fixed point (`measure` recomputes
    it from the average balances)."""
    rng = random.Random(f"aegis-m2-{template}")
    for _ in range(EXAMPLES):
        values, bs, debt = generate(rng, template)
        aset = assumption_set(horizon=HORIZON, **values)
        assert_invariants(engine.project(direct_history(bs), aset, debt, interest_basis="average"), debt, values)


def test_charges_above_a_carrying_balance_are_refused_never_capped():
    """J4, K2 (D-039, D-040): with amortization up to 10 or 30 (half the sets each) and intangible impairments
    up to 10 a year against an opening balance of 50, a set is refused exactly when, and in the year that,
    its cumulative charges first exceed the balance; every other set projects with all invariants. The two
    ranges make both outcomes common, whatever the random stream: about half the sets with the lower range
    and nearly all with the higher are refused, about 745 of 1,000."""
    rng = random.Random("aegis-m2-refusals")
    refused = 0
    for _ in range(EXAMPLES):
        values, bs, debt = generate(rng, "base")
        high = rng.choice((10.0, 30.0))
        values["amortization"] = [rng.uniform(0.0, high) for _ in range(HORIZON)]
        values["impairment_intangibles"] = [rng.uniform(0.0, 10.0) for _ in range(HORIZON)]
        charges = [a + i for a, i in zip(values["amortization"], values["impairment_intangibles"], strict=True)]
        over = next((t for t in range(1, HORIZON + 1) if sum(charges[:t]) > BS_2024["intangibles"]), None)
        try:
            m = engine.project(direct_history(bs), assumption_set(horizon=HORIZON, **values), debt)
        except ValueError as exc:
            assert over is not None and f"FY{2024 + over}: the set drives intangibles" in str(exc), str(exc)
            refused += 1
            continue
        assert over is None
        assert_invariants(m, debt, values)
    assert EXAMPLES / 4 < refused < EXAMPLES * 9 / 10, refused  # about 745 expected (docstring)


def test_generated_opening_balance_sheets_foot():
    rng = random.Random("aegis-m2-opening")
    for _ in range(50):
        _, bs, _ = generate(rng, "base")
        lines = BS_2024 | bs
        assert close(sum(lines[k] for k in ASSETS), sum(lines[k] for k in LIABILITIES) + lines["total_equity"])


def test_the_direct_history_equals_the_pandas_path():
    assert direct_history() == synthetic_history()
    assert direct_history().period_end == {2024: date(2024, 12, 31)}
