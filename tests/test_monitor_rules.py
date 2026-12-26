"""Slice 5a: the monitor's frozen rules, risk dimensions and eligibility rule (D-156)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from aegis import cli
from aegis.monitor import rules as mr

FIRED, CLEARED, UNAVAILABLE = mr.FIRED, mr.CLEARED, mr.UNAVAILABLE


def test_the_approved_rules_are_pinned_and_read():
    assert mr.rules_sha256() == mr.APPROVED_RULES_SHA256
    rules = mr.read_rules()
    assert [r.signal for r in rules] == list(mr.SIGNALS)
    by = {r.signal: r for r in rules}
    assert {r.signal for r in rules if r.anchor} == {"S2", "S4"}
    assert by["S2"].dimension == "profitability" and by["S4"].dimension == "funding"
    assert by["S1"].thresholds == (Decimal("0.5"),) and by["S6"].thresholds == (Decimal(15),)
    assert by["S3"].thresholds == (Decimal("3.0"), Decimal("2.0")) and by["S3"].test == "below_either"
    assert by["S7"].thresholds == (Decimal("0.10"),) and by["S7"].test == "decrease_at_least"
    assert by["S2"].test == "at_most" and by["S2"].thresholds == (Decimal(0),)
    assert {r.dimension for r in rules} == set(mr.DIMENSIONS)
    assert [(i.tool, i.figure, i.year) for i in by["S1"].inputs] == [
        ("leverage", "ratio", "latest"),
        ("leverage", "ratio", "prior"),
    ]


def edited(tmp_path, old, new):
    text = mr.RULES.read_text()
    assert old in text
    path = tmp_path / "rules.csv"
    path.write_text(text.replace(old, new, 1))
    return path


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("signal,dimension", "signal,dim", "header"),
        ("S7,profitability", "S8,profitability", "signals must be"),
        ("S1,leverage", "S1,solvency", "unknown dimension"),
        ("S5,funding,no", "S5,funding,yes", "only S2"),
        ("S2,profitability,yes", "S2,profitability,no", "only S2"),
        ("S2,profitability,yes,at_most", "S2,profitability,yes,at_least", "unknown test"),
        ("below_either,3.0; 2.0", "below_either,3.0", "needs 2 threshold"),
        ("increase_at_least,0.5", "increase_at_least,half", "not a number"),
        ("0.5,x,", "0.5,ratio,", "unknown unit"),
        ("leverage:ratio@prior", "leverage:ratio@latest", "latest and the prior"),
        ("rates:cover_base@latest", "rates:cover_+500bp@latest", "known tool and figure"),
        ("fx:revenue@latest", "sales:revenue@latest", "known tool and figure"),
        ("EBITDA measured and above zero,", " ,", "clears_when and meaning"),
    ],
)
def test_a_malformed_rules_file_is_refused(tmp_path, old, new, message):
    with pytest.raises(ValueError, match=message):
        mr.read_rules(edited(tmp_path, old, new))


def test_a_dimension_without_a_signal_is_refused(tmp_path):
    path = edited(tmp_path, "S6,working_capital", "S6,funding")
    with pytest.raises(ValueError, match="working_capital has no signal"):
        mr.read_rules(path)


def states(**kw):
    return {s: kw.get(s, UNAVAILABLE) for s in mr.SIGNALS}


@pytest.mark.parametrize(
    ("given", "eligible", "why"),
    [
        (states(S2=CLEARED, S1=FIRED), True, ""),
        (states(S4=FIRED, S6=CLEARED), True, ""),
        (states(S2=FIRED, S7=CLEARED), False, "1 of 2 dimensions"),  # one dimension, twice
        (states(S5=CLEARED, S7=FIRED), False, "neither S2"),  # S5 and S7 do not anchor
        (states(S1=FIRED, S3=CLEARED, S6=FIRED), False, "neither S2"),
        (states(S2=UNAVAILABLE, S4=UNAVAILABLE, S1=FIRED, S3=FIRED), False, "neither S2"),
        (states(), False, "0 of 2"),
        (states(S4=CLEARED), False, "1 of 2"),
    ],
)
def test_the_eligibility_rule(given, eligible, why):
    e = mr.eligibility(mr.read_rules(), given)
    assert e.eligible is eligible and why in e.why


def test_assessable_dimensions_and_anchors_are_reported_in_order():
    e = mr.eligibility(mr.read_rules(), states(S6=FIRED, S4=CLEARED, S2=FIRED, S5=UNAVAILABLE))
    assert e.assessable == ("profitability", "funding", "working_capital") and e.anchors == ("S2", "S4")


def test_a_missing_state_is_unavailable_and_unknown_states_are_refused():
    assert not mr.eligibility(mr.read_rules(), {"S2": CLEARED}).eligible
    with pytest.raises(ValueError, match="unknown signal or state"):
        mr.eligibility(mr.read_rules(), {"S2": "maybe"})
    with pytest.raises(ValueError, match="unknown signal or state"):
        mr.eligibility(mr.read_rules(), {"S9": FIRED})


def test_the_command_shows_the_rules_and_refuses_an_unapproved_file(tmp_path, capsys):
    assert cli.main(["monitor", "rules"]) == 0
    text = capsys.readouterr().out
    assert "approved" in text and "not a rating, a recommendation or a probability of default" in text
    assert "S2 (anchor)" in text and "S4 (anchor)" in text and "leaves the G4 count" in text
    changed = edited(tmp_path, "increase_at_least,15", "increase_at_least,20")
    assert cli.main(["monitor", "rules", "--rules", str(changed)]) == cli.EXIT_QA_FAILED
    assert "not the approved rules file" in capsys.readouterr().err
    assert cli.main(["monitor", "rules", "--rules", str(tmp_path / "none.csv")]) == cli.EXIT_NOT_FOUND


def test_the_rules_file_has_no_evaluation_yet():
    """5a freezes; nothing in the package evaluates a signal against figures (that is slice 5b)."""
    source = Path(mr.__file__).read_text()
    assert "def evaluate" not in source and "def signal" not in source


def test_one_policy_hash_covers_the_file_and_every_constant(monkeypatch, capsys):
    assert mr.policy_sha256() == mr.APPROVED_POLICY_SHA256
    p = mr.policy()
    assert p["rules_sha256"] == mr.APPROVED_RULES_SHA256 and p["watch_alone"] == ["S2", "S4"]
    for name, value in (("MIN_DIMENSIONS", 3), ("WATCH_MIN_DIMENSIONS", 1), ("YEAR_GAP_DAYS", (350, 380)),
                        ("ANCHORS", {"S2": "profitability"}), ("WATCH_ALONE", ("S2",)),
                        ("FIRES_AT_EQUALITY", {**mr.FIRES_AT_EQUALITY, "below": True}),
                        ("COMPARE", {**mr.COMPARE, "S7": ()}), ("POSITIVE_PRIOR", {})):  # fmt: skip
        with monkeypatch.context() as m:
            m.setattr(mr, name, value)
            assert mr.policy_sha256() != mr.APPROVED_POLICY_SHA256, name
            assert cli.main(["monitor", "rules"]) in (cli.EXIT_QA_FAILED, cli.EXIT_NOT_FOUND)
            err = capsys.readouterr().err
            assert "monitor policy" in err or "only S2" in err  # an anchor change is caught by the reader first


def test_comparability_inputs_are_4a_measures_and_s7_checks_revenue_only():
    from aegis.treasury import inputs as tin

    measures = {m.name for m in tin.read_map()}
    assert all(set(v) <= measures for v in mr.COMPARE.values())
    assert mr.COMPARE["S7"] == ("revenue",) and mr.POSITIVE_PRIOR == {"S7": "revenue"}
    assert {"receivables", "inventory", "payables"} <= set(mr.COMPARE["S6"])
    from aegis.treasury import leverage as tle

    assert set(mr.COMPARE["S1"]) == set(tle.COMPARED)


def test_boundaries_and_the_watchlist_rule_are_frozen_as_written():
    assert mr.FIRES_AT_EQUALITY == {"increase_at_least": True, "decrease_at_least": True, "at_most": True,
                                    "below": False, "below_either": False, "need_above_cash": False}  # fmt: skip
    assert set(mr.FIRES_AT_EQUALITY) == set(mr.TESTS)
    assert mr.WATCH_MIN_DIMENSIONS == 2 and mr.MIN_DIMENSIONS == 2 and mr.YEAR_GAP_DAYS == (357, 371)
