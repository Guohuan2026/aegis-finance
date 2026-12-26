"""Slice 4c: interest-rate shocks on debt refinanced within a year (Codex NNN; D-151)."""

from __future__ import annotations

import argparse
import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from aegis import cli
from aegis.treasury import inputs as tin
from aegis.treasury import rates as tra
from aegis.xbrl.filing import Fact, Filing
from tests.test_treasury_funding import END, M, extract, val
from tests.test_treasury_inputs import universe  # noqa: F401 (the faked gate fixture)


def money(r, name):
    x = r[name]
    return None if x.value is None else x.value / M


def test_all_debt_due_within_a_year_is_refinanced_once():
    r = tra.rates(extract())  # short-term borrowings 30 + scheduled principal 70
    assert money(r, "rollover") == 30 and money(r, "current_maturities") == 70 and money(r, "refinancing") == 100
    assert money(r, "change_+100bp") == 1 and money(r, "change_+300bp") == 3 and money(r, "change_-100bp") == -1
    assert money(r, "change_+200bp") == 2
    nothing = tra.rates(extract(val("short_term_borrowings", None, "absent"), val("maturity_year_1", 0)))
    assert str(nothing["change_-100bp"].value) == "0"  # never "-0"


def test_a_floating_loan_due_this_year_is_counted_once_in_refinancing():
    # a variable-rate term loan maturing within the year is part of scheduled principal: never added again
    r = tra.rates(extract(val("maturity_year_1", 70)))
    assert money(r, "refinancing") == 100
    assert r["floating_outside"].value is None and "not built" in r["floating_outside"].why


def test_an_unsplit_debtcurrent_proxy_is_one_labelled_bucket():
    r = tra.rates(extract(val("debt_current", 120), val("short_term_borrowings", None, "other_measure")))
    assert money(r, "refinancing") == 120 and r["refinancing"].proxy and "not split" in r["refinancing"].source
    assert r["rollover"].value is None and r["current_maturities"].value is None
    assert "cannot be split" in r["rollover"].why
    assert money(r, "change_+100bp") == Decimal("1.2") and r["change_+100bp"].proxy


def test_an_unknown_balance_is_never_a_zero():
    r = tra.rates(extract(val("short_term_borrowings", None, "missing")))
    assert r["refinancing"].value is None and "short_term_borrowings: missing" in r["refinancing"].why
    for bp in ("+100bp", "+300bp", "-100bp"):
        assert r[f"change_{bp}"].value is None and r[f"interest_{bp}"].value is None


def test_shocked_interest_and_coverage():
    got = extract(val("interest_expense", 10), val("operating_income", 50))
    r = tra.rates(got)
    assert money(r, "interest_expense") == 10 and r["cover_base"].value == 5
    assert money(r, "interest_+300bp") == 13 and r["cover_+300bp"].value == Decimal(50) / 13
    assert money(r, "interest_-100bp") == 9
    debt_only = tra.rates(extract(val("interest_expense", None, "other_measure"),
                                  val("interest_expense_debt", 8), val("operating_income", 40)))  # fmt: skip
    assert money(debt_only, "interest_expense") == 8 and debt_only["interest_expense"].proxy
    assert debt_only["cover_+100bp"].proxy


def test_coverage_is_suppressed_for_nonpositive_interest_or_missing_income():
    none = tra.rates(extract(val("interest_expense", 0), val("operating_income", 50)))
    assert none["cover_base"].value is None and "not positive" in none["cover_base"].why
    assert money(none, "interest_-100bp") == -1 and none["cover_-100bp"].value is None
    absent = tra.rates(extract(val("interest_expense", 10), val("operating_income", None, "absent")))
    assert absent["cover_base"].value is None and "operating_income: absent" in absent["cover_base"].why


def test_the_cash_offset_is_shown_apart_and_never_netted():
    r = tra.rates(extract(val("interest_expense", 10)))
    assert money(r, "cash_offset_+300bp") == Decimal("2.4")  # usable cash 80 x 3%
    assert money(r, "interest_+300bp") == 13  # not 13 - 2.4
    restricted_only = tra.rates(extract(val("cash", None, "other_measure")))
    assert restricted_only["cash_offset_+300bp"].value is None


def test_tagged_percentages_are_the_filers_own_undimensioned_year_end_facts():
    def fact(concept, value, end=END, dims=(), entity="0000000042"):
        return Fact(concept, Decimal(value), 4, None, end, "xbrli:pure", dims, entity=entity)

    filing = Filing(facts=[fact("us-gaap:ShortTermDebtPercentageBearingVariableInterestRate", "0.25"),
                           fact("oxy:VariableRateDebtAsPercentageOfLongTermDebtGross", "0.1"),
                           fact("us-gaap:ShortTermDebtPercentageBearingVariableInterestRate", "0.5",
                                end=date(2024, 12, 31)),
                           fact("us-gaap:LongTermDebtPercentageBearingVariableInterestRate", "0.3",
                                dims=(("us-gaap:DebtInstrumentAxis", "x:TermLoanMember"),)),
                           fact("us-gaap:LongTermDebtPercentageBearingVariableInterestRate", "0.4", entity="99")],
                    folder=Path("."), entry="x", roles=[], calculation={}, domains={})  # fmt: skip
    got = extract()
    assert tra.percentages(filing, got) == [("ShortTermDebtPercentageBearingVariableInterestRate", Decimal("0.25")),
                                            ("VariableRateDebtAsPercentageOfLongTermDebtGross",
                                             Decimal("0.1"))]  # fmt: skip


def test_csv_rows_carry_bucket_overlap_scope_and_information_rows():
    got = extract()
    rows = tra.csv_rows(42, "EXAMPLE", got, tra.rates(got), [("ShortTermDebtPercentageBearingVariableInterestRate",
                                                              Decimal("0.25"))])  # fmt: skip
    by = {r["figure"]: r for r in rows}
    assert set(by["refinancing"]) == set(tra.CSV_FIELDS) and by["refinancing"]["label"] == tra.LABEL
    assert by["rollover"]["overlap"] == "inside refinancing" and by["refinancing"]["overlap"] == "counted once"
    assert by["change_+100bp"]["scope"] == tra.PARTIAL and by["interest_expense"]["scope"] == ""
    assert by["floating_outside"]["available"] == "no"
    info = by["info_ShortTermDebtPercentageBearingVariableInterestRate"]
    assert info["scope"] == "information only" and info["value"] == "0.25"


def test_the_command_over_the_universe(monkeypatch, tmp_path, capsys):
    class Candidate:
        cik = 42

    class Counted:
        position = 3
        candidate = Candidate()

    class Outcome:
        counted = (Counted(),)

    choice = tin.Choice(42, "EXAMPLE CORP", tmp_path / "x.zip", "0000000042-26-000001", None, None, None, "")

    def fake(args, measures, digest, approved, also=None):
        got = extract()
        also(42, Filing(Path("."), "x", [], [], {}, {}), got)
        return Outcome(), [(3, choice, got)]

    monkeypatch.setattr(cli, "_treasury_universe", fake)
    out = tmp_path / "rates.csv"
    assert cli.main(["treasury", "rates", "--write", str(out)]) == 0
    text = capsys.readouterr().out
    assert "not a forecast" in text and "EXAMPLE CORP" in text and tra.PARTIAL in text
    rows = list(csv.DictReader(out.open()))
    assert {r["figure"] for r in rows} >= {"refinancing", "change_+300bp", "cover_-100bp", "cash_offset_+100bp"}
    monkeypatch.setattr(cli, "_treasury_universe", lambda *a, **k: (cli.EXIT_QA_FAILED, None))
    assert cli.main(["treasury", "rates"]) == cli.EXIT_QA_FAILED


HSY = Path("data/raw/sec/2026-12-14-2/hsy") / (
    "Archives__edgar__data__47111__000162828026008586__0001628280-26-008586-xbrl.zip"
)


@pytest.mark.skipif(not HSY.exists(), reason="the raw SEC snapshot is not present")
def test_hershey_fy2025_reference(tmp_path):
    out = tmp_path / "hsy.csv"
    assert cli.main(["treasury", "rates", "--zip", str(HSY), "--write", str(out)]) == 0
    by = {r["figure"]: r for r in csv.DictReader(out.open())}
    assert by["refinancing"]["value"] == "718546000"  # short-term debt 218.5 + scheduled principal 500.0
    assert by["change_+100bp"]["value"] == "7185460"
    assert by["interest_expense"]["value"] == "224806000"
    assert round(Decimal(by["cover_base"]["value"]), 2) == Decimal("6.41")
    assert by["cash_offset_+100bp"]["available"] == "no"  # no usable cash (D-150)


@pytest.mark.usefixtures("universe")
def test_the_shared_universe_loop_hands_each_loaded_filing_to_the_caller():
    from tests.test_treasury_inputs import statuses_filing

    seen = []
    args = argparse.Namespace(map=tin.MAP, as_of=date(2026, 11, 28), ranked=Path("r"), approvals=Path("a"),
                              raw=Path("data/raw/sec"), cache=Path("c"), manifest=Path("m"), defects=Path("d"),
                              reviews=Path("v"))  # fmt: skip
    measures = tin.read_map(args.map)
    _, results = cli._treasury_universe(args, measures, tin.APPROVED_MAP_SHA256, True,
                                        also=lambda cik, filing, got: seen.append((cik, filing, got)))  # fmt: skip
    assert len(results) == 1 and [s[0] for s in seen] == [42]
    assert seen[0][2] is results[0][2] and len(seen[0][1].facts) == len(statuses_filing().facts)
