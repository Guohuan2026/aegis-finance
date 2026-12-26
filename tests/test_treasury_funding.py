"""Slice 4b: cash conversion cycle and the no-rollover funding stress (Codex MMM; D-150)."""

from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from aegis import cli
from aegis.treasury import funding as tfu
from aegis.treasury import inputs as tin

END, PRIOR, START = date(2025, 12, 31), date(2024, 12, 31), date(2025, 1, 1)
M = Decimal(1_000_000)
FLOWS = {"revenue", "cost_of_sales", "capex", "cfo", "dividends", "dividends_common", "operating_income"}


def val(measure, amount=None, status="reported", offset=0, concept="", detail=""):
    flow = measure in FLOWS
    end = END if offset == 0 else PRIOR
    return tin.Value(measure, offset, START if flow else None, end, status,
                     None if amount is None else Decimal(amount) * M, concept or f"us-gaap:{measure}", 0, "",
                     detail)  # fmt: skip


def extract(*values, drop=()):
    """A plain issuer: revenue 3650, cost 1825, receivables 100/80, inventory 50/50, payables 60/40, debt and cash."""
    base = {
        ("revenue", 0): val("revenue", 3650),
        ("cost_of_sales", 0): val("cost_of_sales", 1825),
        ("receivables", 0): val("receivables", 100),
        ("receivables", -1): val("receivables", 80, offset=-1),
        ("inventory", 0): val("inventory", 50),
        ("inventory", -1): val("inventory", 50, offset=-1),
        ("payables", 0): val("payables", 60),
        ("payables", -1): val("payables", 40, offset=-1),
        ("short_term_borrowings", 0): val("short_term_borrowings", 30),
        ("commercial_paper", 0): val("commercial_paper", None, "absent"),
        ("maturity_year_1", 0): val("maturity_year_1", 70),
        ("current_long_term_debt", 0): val("current_long_term_debt", 69),
        ("debt_current", 0): val("debt_current", None, "other_measure"),
        ("capex", 0): val("capex", 200),
        ("cfo", 0): val("cfo", 150),
        ("dividends", 0): val("dividends", 40),
        ("cash", 0): val("cash", 60),
        ("short_term_investments", 0): val("short_term_investments", 20),
        ("cash_including_restricted", 0): val("cash_including_restricted", 90, "off_statement"),
    }
    for v in values:
        base[(v.measure, v.offset)] = v
    for key in drop:
        base.pop(key)
    return tin.Extract("x.zip", "0000000042-26-000001", "0000000042", END, tin.APPROVED_MAP_SHA256,
                       list(base.values()), [])  # fmt: skip


def money(f, name):
    x = f[name]
    return None if x.value is None else x.value / M


def test_the_cash_cycle_uses_average_balances_and_the_years_days():
    f = tfu.funding(extract())
    assert tfu.fiscal_days(extract()) == 365
    assert f["dso"].value == Decimal(90) / 3650 * 365  # average receivables 90 over revenue 3650
    assert f["dio"].value == Decimal(50) / 1825 * 365
    assert f["dpo"].value == Decimal(50) / 1825 * 365
    assert f["ccc"].value == f["dso"].value + f["dio"].value - f["dpo"].value
    assert f["dso_less_dpo"].value == f["dso"].value - f["dpo"].value
    leap = extract(val("revenue", 3660), val("cost_of_sales", 1830))
    leap.values = [tin.Value(v.measure, v.offset, date(2024, 12, 31) if v.start else None, v.end, v.status, v.value,
                             v.concept, v.decimals, v.caption, v.detail) for v in leap.values]  # fmt: skip
    assert tfu.fiscal_days(leap) == 366


def test_no_inventory_line_leaves_the_cycle_unavailable_but_shows_dso_less_dpo():
    f = tfu.funding(extract(val("inventory", None, "absent", detail="the statement presents no line of this kind"),
                            val("inventory", None, "absent", offset=-1)))  # fmt: skip
    assert f["dio"].value is None and "inventory: absent" in f["dio"].why
    assert f["ccc"].value is None and "DIO unavailable" in f["ccc"].why
    assert f["dso_less_dpo"].available  # MMM1 B: shown on its own


@pytest.mark.parametrize(
    "change, why",
    [
        (val("receivables", 1, "other_measure", offset=-1), "receivables (prior year end): other_measure"),
        (val("revenue", None, "unmapped"), "revenue: unmapped"),
        (val("cost_of_sales", -5), "cost_of_sales is not positive"),
    ],
)
def test_a_cycle_part_without_usable_inputs_is_unavailable(change, why):
    f = tfu.funding(extract(change))
    assert f["ccc"].value is None and why in f["ccc"].why


def test_debt_due_prefers_scheduled_principal_and_never_double_counts():
    f = tfu.funding(extract())
    assert money(f, "debt_due_12m") == 100 and "scheduled principal" in f["debt_due_12m"].source  # 30 + 70, not 69
    g = tfu.funding(extract(val("maturity_year_1", None, "not_tagged")))
    assert money(g, "debt_due_12m") == 99 and "carrying value" in g["debt_due_12m"].source
    h = tfu.funding(extract(val("maturity_year_1", None, "not_tagged"),
                            val("current_long_term_debt", None, "other_measure"),
                            val("current_long_term_debt_and_leases", 75)))  # fmt: skip
    assert money(h, "debt_due_12m") == 105 and "includes finance leases" in h["debt_due_12m"].source


def test_commercial_paper_is_added_only_as_its_own_line_beside_short_term_borrowings():
    beside = tfu.funding(extract(val("commercial_paper", 10)))
    assert money(beside, "debt_due_12m") == 110
    note = tfu.funding(extract(val("commercial_paper", 10, "off_statement")))
    assert money(note, "debt_due_12m") == 100 and "not added" in note["debt_due_12m"].source
    alone = tfu.funding(extract(val("short_term_borrowings", None, "absent"), val("commercial_paper", 10)))
    assert money(alone, "debt_due_12m") == 80
    instead = tfu.funding(extract(val("short_term_borrowings", None, "other_measure"), val("commercial_paper", 10)))
    assert money(instead, "debt_due_12m") == 80 and "short-term line" in instead["debt_due_12m"].source
    unproven = tfu.funding(extract(val("short_term_borrowings", None, "absent"),
                                   val("commercial_paper", 10, "off_statement")))  # fmt: skip
    assert unproven["debt_due_12m"].value is None and "commercial_paper: off_statement" in unproven["debt_due_12m"].why


def test_no_separate_line_counts_as_none_labelled_and_unresolved_lines_fall_back_or_fail():
    none = tfu.funding(extract(val("short_term_borrowings", None, "absent")))
    assert money(none, "debt_due_12m") == 70 and "zero not proven" in none["debt_due_12m"].source
    line = tfu.funding(extract(val("debt_current", 120), val("short_term_borrowings", None, "other_measure")))
    assert money(line, "debt_due_12m") == 120 and line["debt_due_12m"].proxy  # the statement's single line
    assert "single current-debt line" in line["debt_due_12m"].source
    proxy = tfu.funding(extract(val("short_term_borrowings", None, "unmapped"),
                                val("debt_current", 95, "off_statement")))  # fmt: skip
    assert money(proxy, "debt_due_12m") == 95 and "decomposition being unresolved" in proxy["debt_due_12m"].source
    gone = tfu.funding(extract(val("short_term_borrowings", None, "missing")))
    assert gone["debt_due_12m"].value is None and "short_term_borrowings: missing" in gone["debt_due_12m"].why
    assert gone["need_before_dividends"].value is None and gone["shortfall_after"].value is None


def test_usable_cash_counts_investments_once_and_restricted_cash_only_as_an_upper_bound():
    f = tfu.funding(extract())
    assert money(f, "usable_cash") == 80 and money(f, "cash_upper_bound") == 110
    combined = tfu.funding(extract(val("cash", None, "other_measure"), val("cash_and_short_term_investments", 85)))
    assert money(combined, "usable_cash") == 85
    only = tfu.funding(extract(val("cash", None, "other_measure")))
    assert only["usable_cash"].value is None and only["shortfall_after"].value is None
    assert money(only, "cash_upper_bound") == 110 and only["cash_upper_bound"].proxy
    assert money(only, "shortfall_after_upper_bound") == 80 and only["shortfall_after_upper_bound"].proxy  # 190 - 110
    no_sti = tfu.funding(extract(val("short_term_investments", None, "absent")))
    assert money(no_sti, "usable_cash") == 60 and "no short-term investments line" in no_sti["usable_cash"].source


def test_the_funding_need_shortfall_and_coverage():
    f = tfu.funding(extract())
    # need before = 100 + 200 - 150 = 150; after = 190; cash 80
    assert money(f, "need_before_dividends") == 150 and money(f, "need_after_dividends") == 190
    assert money(f, "shortfall_before") == 70 and money(f, "shortfall_after") == 110
    assert f["coverage_after"].value == Decimal(80) / 190
    covered = tfu.funding(extract(val("cfo", 260)))  # need 40 against cash 80
    assert money(covered, "shortfall_before") == 0 and covered["coverage_before"].value == 2
    loss = tfu.funding(extract(val("cfo", -50)))  # negative operating cash flow adds to the need
    assert money(loss, "need_before_dividends") == 350
    rich = tfu.funding(extract(val("cfo", 500)))
    assert money(rich, "need_before_dividends") == -200 and money(rich, "shortfall_before") == 0
    assert rich["coverage_before"].value is None and "self-funded" in rich["coverage_before"].why
    assert tfu.self_funded(rich, "before") and tfu.self_funded(rich, "after")


def test_dividends_common_only_are_partial_and_missing_dividends_keep_the_pre_dividend_result():
    common = tfu.funding(extract(val("dividends", None, "other_measure"), val("dividends_common", 30)))
    assert money(common, "dividends") == 30 and common["dividends"].proxy and "partial" in common["dividends"].source
    assert common["need_after_dividends"].proxy
    gone = tfu.funding(extract(val("dividends", None, "unmapped")))
    assert gone["need_after_dividends"].value is None and money(gone, "need_before_dividends") == 150
    none = tfu.funding(extract(val("dividends", None, "absent")))
    assert money(none, "dividends") == 0 and "zero not proven" in none["dividends"].source


def test_buybacks_are_not_part_of_the_need():
    f = tfu.funding(extract(val("buybacks", 999)))
    assert money(f, "need_after_dividends") == 190 and "buybacks" not in f.figures


def test_csv_rows_carry_availability_source_proxy_and_reason():
    got = extract(val("cash", None, "other_measure"))
    rows = tfu.csv_rows(42, "EXAMPLE", got, tfu.funding(got))
    by = {r["figure"]: r for r in rows}
    assert set(by["dso"]) == set(tfu.CSV_FIELDS) and by["dso"]["stress"] == tfu.STRESS
    assert by["usable_cash"]["available"] == "no" and "cash: other_measure" in by["usable_cash"]["why"]
    assert by["cash_upper_bound"]["proxy"] == "yes" and by["need_before_dividends"]["value"] == "150000000"
    assert by["dso"]["map_sha256"] == tin.APPROVED_MAP_SHA256


@pytest.fixture
def universe(monkeypatch, tmp_path):
    """The counted universe faked: one issuer, extracted from a synthetic 4a extract."""

    class Candidate:
        cik = 42

    class Counted:
        position = 3
        candidate = Candidate()

    class Outcome:
        counted = (Counted(),)

    choice = tin.Choice(42, "EXAMPLE CORP", tmp_path / "x.zip", "0000000042-26-000001", None, None, None, "")
    monkeypatch.setattr(cli, "_treasury_universe", lambda *a: (Outcome(), [(3, choice, extract())]))
    return choice


def test_the_command_over_the_universe(universe, tmp_path, capsys):
    out = tmp_path / "funding.csv"
    assert cli.main(["treasury", "funding", "--write", str(out)]) == 0
    text = capsys.readouterr().out
    assert tfu.STRESS in text and "EXAMPLE CORP" in text and "not a rating or advice" in text
    rows = list(csv.DictReader(out.open()))
    assert {r["figure"] for r in rows} >= {"ccc", "debt_due_12m", "shortfall_after", "cash_upper_bound"}
    assert all(r["cik"] == "42" for r in rows)


def test_the_command_refuses_what_the_universe_refuses(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_treasury_universe", lambda *a: (cli.EXIT_QA_FAILED, None))
    assert cli.main(["treasury", "funding"]) == cli.EXIT_QA_FAILED


HSY = Path("data/raw/sec/2026-12-14-2/hsy") / (
    "Archives__edgar__data__47111__000162828026008586__0001628280-26-008586-xbrl.zip"
)


@pytest.mark.skipif(not HSY.exists(), reason="the raw SEC snapshot is not present")
def test_hershey_fy2025_reference(capsys, tmp_path):
    out = tmp_path / "hsy.csv"
    assert cli.main(["treasury", "funding", "--zip", str(HSY), "--write", str(out)]) == 0
    by = {r["figure"]: r for r in csv.DictReader(out.open())}
    assert by["debt_due_12m"]["value"] == "718546000"  # short-term debt 218.5 + scheduled principal 500.0
    assert by["usable_cash"]["available"] == "no"  # only cash including restricted cash is presented (MMM3 B)
    assert by["cash_upper_bound"]["value"] == "925859000" and by["cash_upper_bound"]["proxy"] == "yes"
    assert by["need_before_dividends"]["value"] == "-1104199000"  # 718.5 + 454.6 - 2,277.4
    assert by["need_after_dividends"]["value"] == "-18903000"  # + common dividends 1,085.3 (partial)
    assert by["shortfall_after"]["value"] == "0"  # run-rate self-funded
    assert round(Decimal(by["ccc"]["value"]), 1) == Decimal("30.2")


@pytest.mark.parametrize("debt_proxy", [False, True])
@pytest.mark.parametrize("dividends_proxy", [False, True])
def test_a_proxy_input_flags_every_need_shortfall_and_coverage_built_on_it(debt_proxy, dividends_proxy):
    """Either input's proxy flag carries through (open issue 13; Codex BAA1 B; D-218): debt due's into the need before
    and after dividends, the dividends' into the need after, and the need's into its shortfall and coverage."""
    rows = []
    if debt_proxy:  # the statement's single current-debt line
        rows += [val("debt_current", 120), val("short_term_borrowings", None, "other_measure")]
    if dividends_proxy:  # common dividends only (partial)
        rows += [val("dividends", None, "other_measure"), val("dividends_common", 30)]
    f = tfu.funding(extract(*rows))
    assert f["debt_due_12m"].proxy is debt_proxy and f["dividends"].proxy is dividends_proxy
    assert f["need_before_dividends"].available and f["need_after_dividends"].available
    assert f["need_before_dividends"].proxy is debt_proxy
    assert f["need_after_dividends"].proxy is (debt_proxy or dividends_proxy)
    for label, flagged in (("before", debt_proxy), ("after", debt_proxy or dividends_proxy)):
        assert f[f"shortfall_{label}"].available and f[f"shortfall_{label}"].proxy is flagged
        assert f[f"coverage_{label}"].available and f[f"coverage_{label}"].proxy is flagged
        assert f[f"shortfall_{label}_upper_bound"].proxy  # the upper bound is always a proxy (restricted cash)
