"""M2 assumption sets: schema, bases, content hash and approval rules. Synthetic data only."""

from datetime import date
from pathlib import Path

import pytest
from model_support import BASE_ITEMS

from aegis.model import assumptions as asm

ROOT = Path(__file__).resolve().parents[1]
TOML = ROOT / "tests/fixtures/assumptions_synthetic.toml"


def items(**changes):
    out = {k: {"values": v, "basis": "judgment:test"} for k, v in BASE_ITEMS.items()}
    for key, change in changes.items():
        out[key] = out[key] | change if isinstance(change, dict) else change
    return out


def build(**kw):
    args = {"cik": 999, "scenario": "base", "as_of": date(2025, 3, 3), "horizon_years": 3, "items": items()} | kw
    return asm.build(**args)


def test_toml_set_loads_with_one_value_per_year():
    s = asm.load_toml(TOML)
    assert (s.cik, s.scenario, s.as_of, s.horizon_years, s.status) == (999, "base", date(2025, 3, 3), 3, "draft")
    assert s.get("revenue_growth").values == (0.05, 0.04, 0.03)
    assert s.get("gross_margin").values == (0.4, 0.4, 0.4)  # one number applies to every year
    assert s.value("amortization", 3) == 4.0
    assert s.get("tax_rate").basis == "guidance:0000000999-25-000001"
    assert s.pending_judgments() == ["refinance_share"]


def test_set_id_is_a_content_hash_of_values_and_bases_not_of_approval():
    a = build()
    assert a.set_id == build().set_id and len(a.set_id) == 64
    assert build(items=items(tax_rate={"values": 0.26})).set_id != a.set_id
    assert build(items=items(tax_rate={"basis": "judgment:other"})).set_id != a.set_id
    assert build(status="approved", approved_by="Guohuan").set_id == a.set_id


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"items": {k: v for k, v in items().items() if k != "tax_rate"}}, "missing \\['tax_rate'\\]"),
        ({"items": items() | {"cocoa": {"values": 1.0, "basis": "judgment:test"}}}, "unknown \\['cocoa'\\]"),
        ({"items": items(tax_rate={"basis": "my guess"})}, "basis 'my guess'"),
        ({"items": items(tax_rate={"basis": ""})}, "basis ''"),
        ({"items": items(tax_rate={"values": 0.9})}, "tax_rate: value 0.9 outside"),
        ({"items": items(revenue_growth={"values": [0.1, 0.2]})}, "2 values for a 3-year horizon"),
        ({"items": items(gross_margin={"values": float("nan")})}, "gross_margin: value nan"),
        ({"items": items(refinance_tenor_years={"values": 7.5})}, "not a whole number of years"),
        ({"horizon_years": 0}, "horizon_years must be"),
        ({"status": "final"}, "status must be one of"),
        ({"status": "approved"}, "needs approved_by"),
        ({"status": "approved", "approved_by": "Guohuan",
          "items": items(min_cash={"basis": "judgment:pending"})}, "cannot hold pending judgments"),
    ],
)  # fmt: skip
def test_invalid_sets_are_refused(change, message):
    with pytest.raises(ValueError, match=message):
        build(**change)


def test_historical_bases_must_equal_the_history():
    history = {"gross_margin": {2022: 0.30, 2023: 0.40, 2024: 0.50}, "implied_interest_rate": {2023: 0.03, 2024: 0.05}}
    good = build(items=items(gross_margin={"values": 0.40, "basis": "hist_avg_3y"},
                             valve_rate={"values": 0.05, "basis": "hist_last:implied_interest_rate"}))  # fmt: skip
    assert asm.verify_history_bases(good, history) == []
    bad = build(items=items(gross_margin={"values": 0.41, "basis": "hist_avg_3y"}))
    [problem] = asm.verify_history_bases(bad, history)
    assert problem.startswith("gross_margin: hist_avg_3y is 0.3999") and "over FY2022-FY2024" in problem
    assert problem.endswith("set says (0.41, 0.41, 0.41)")
    short = build(items=items(valve_rate={"values": 0.04, "basis": "hist_avg_3y:implied_interest_rate"}))
    assert "needs 3 defined years" in asm.verify_history_bases(short, history)[0]
    unknown = build(items=items(cash_rate={"values": 0.02, "basis": "hist_last:no_such_driver"}))
    assert asm.verify_history_bases(unknown, history) == ["cash_rate: no historical driver 'no_such_driver'"]
