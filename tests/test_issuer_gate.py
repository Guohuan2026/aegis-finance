"""M4 slice 1c (Codex FFF1-FFF5): the periods a 10-K statement presents, nil captions, and the issuer gate."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest
import xbrl_fixture as fx
from test_xbrl_ingest import filing_zip

from aegis import cli
from aegis.qa import footing, gate
from aegis.xbrl.filing import Fact, Filing, Role

BS, IS, CF = "http://x/role/BS", "http://x/role/IS", "http://x/role/CF"
CALC = {
    BS: [("us-gaap:Assets", "us-gaap:Cash", Decimal(1)), ("us-gaap:Assets", "us-gaap:OtherAssets", Decimal(1)),
         ("us-gaap:LiabilitiesAndStockholdersEquity", "us-gaap:Liabilities", Decimal(1)),
         ("us-gaap:LiabilitiesAndStockholdersEquity", "us-gaap:CommitmentsAndContingencies", Decimal(1)),
         ("us-gaap:LiabilitiesAndStockholdersEquity", "us-gaap:StockholdersEquity", Decimal(1))],
    IS: [("us-gaap:NetIncomeLoss", "us-gaap:Revenues", Decimal(1)),
         ("us-gaap:NetIncomeLoss", "us-gaap:CostOfRevenue", Decimal(-1))],
    CF: [("us-gaap:NetCashProvidedByUsedInOperatingActivities", "us-gaap:NetIncomeLoss", Decimal(1)),
         ("us-gaap:NetCashProvidedByUsedInOperatingActivities", "us-gaap:OtherNoncashIncomeExpense", Decimal(1))],
}  # fmt: skip
ROLES = [Role(BS, "1 - Statement - Balance Sheets", True), Role(IS, "2 - Statement - Statements of Income", True),
         Role(CF, "3 - Statement - Statements of Cash Flows", True)]  # fmt: skip
ENDS = [date(2023, 12, 31), date(2024, 12, 31), date(2025, 12, 31)]
TABLES = {"BS": "/html/body/table[1]", "IS": "/html/body/table[2]", "CF": "/html/body/table[3]"}


def year(end: date) -> tuple[date, date]:
    return (date(end.year, 1, 1), end)


def f(concept, period, value, table=None, *, nil=False, shown=None, dims=()):
    start, end = period if isinstance(period, tuple) else (None, period)
    v = None if value is None else Decimal(value)
    return Fact(concept, v, -6, start, end, "iso4217:USD", dims, nil, table, shown)


def facts(inline: bool = True, ends=ENDS, bs_ends=ENDS[1:]) -> list[Fact]:
    t = (lambda k: TABLES[k]) if inline else (lambda k: None)
    out = []
    for e in ends:
        p = year(e)
        out += [f("us-gaap:Revenues", p, 900e6, t("IS")), f("us-gaap:CostOfRevenue", p, 600e6, t("IS")),
                f("us-gaap:NetIncomeLoss", p, 300e6, t("IS")), f("us-gaap:NetIncomeLoss", p, 300e6, t("CF")),
                f("us-gaap:OtherNoncashIncomeExpense", p, 50e6, t("CF")),
                f("us-gaap:NetCashProvidedByUsedInOperatingActivities", p, 350e6, t("CF"))]  # fmt: skip
    for e in bs_ends:
        out += [
            f("us-gaap:Assets", e, 1000e6, t("BS")),
            f("us-gaap:Cash", e, 700e6, t("BS")),
            f("us-gaap:OtherAssets", e, 300e6, t("BS")),
            f("us-gaap:Liabilities", e, 600e6, t("BS")),
            f("us-gaap:StockholdersEquity", e, 400e6, t("BS")),
            f("us-gaap:LiabilitiesAndStockholdersEquity", e, 1000e6, t("BS")),
            f("us-gaap:CommitmentsAndContingencies", e, None, t("BS"), nil=True, shown="" if inline else None),
        ]
    return out


def foot(items, captions=frozenset({"us-gaap:CommitmentsAndContingencies"})) -> pd.DataFrame:
    return footing.foot(Filing(Path("x"), "x.htm", items, ROLES, CALC, {}), pairs={}, captions=captions)


def status(rows, statement=None):
    part = rows if statement is None else rows[rows.statement == statement]
    return sorted(part.status.tolist())


def test_three_years_and_two_balance_sheets_pass_and_the_caption_is_noted():
    rows = foot(facts())
    assert status(rows) == ["pass"] * (2 * 2 + 3 + 3)
    notes = rows[rows.total == "us-gaap:LiabilitiesAndStockholdersEquity"].detail
    assert notes.str.contains("caption with no amount").all()


def test_quarters_and_older_balance_sheets_are_not_presented():
    q = (date(2025, 10, 1), date(2025, 12, 31))
    extra = [f("us-gaap:NetIncomeLoss", q, 80e6, TABLES["IS"]), f("us-gaap:Revenues", q, 200e6, TABLES["IS"]),
             f("us-gaap:Assets", date(2023, 12, 31), 900e6, TABLES["BS"]),
             f("us-gaap:Assets", date(2025, 9, 30), 950e6, "/html/body/table[9]")]  # fmt: skip
    rows = foot(facts() + extra)
    shown = rows[rows.status == "not_presented"]
    assert sorted(map(str, shown.end)) == ["2023-12-31", "2025-09-30", "2025-12-31"]
    assert not rows.status.isin(["fail", "missing_input"]).any()


def test_an_older_fourth_year_is_not_presented():
    old = year(date(2022, 12, 31))
    rows = foot([*facts(), f("us-gaap:NetIncomeLoss", old, 250e6, TABLES["IS"])])
    assert rows[rows.end == old[1]].status.tolist() == ["not_presented"]
    assert not rows.status.isin(["fail", "missing_input"]).any()


def test_inline_text_and_table_are_read_from_the_document():
    from lxml import etree

    from aegis.xbrl.filing import _inline

    class ModelInlineFact(etree.ElementBase):
        pass

    parser = etree.XMLParser()
    parser.set_element_class_lookup(etree.ElementDefaultClassLookup(element=ModelInlineFact))
    page = (
        '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>x</p>'
        "<table><tr><td><b> 1,2<i>34</i> </b></td></tr></table></body></html>"
    )
    root = etree.fromstring(page, parser)
    ns = "{http://www.w3.org/1999/xhtml}"
    cell = root.find(f".//{ns}b")
    assert _inline(cell) == ("/*/*/*[2]", "1,234")
    assert _inline(root.find(f".//{ns}p")) == (None, "x")
    assert _inline(object()) == (None, None)


def test_fewer_than_three_fiscal_years_is_missing_input():
    rows = foot(facts(ends=ENDS[1:]))
    gaps = rows[rows.status == "missing_input"]
    assert set(gaps.statement) == {"income_statement", "cash_flow"}
    assert gaps.detail.str.contains("only 2 of the 3 fiscal years").all()


def test_an_expected_year_without_its_anchor_is_missing_input_not_skipped():
    items = [x for x in facts() if not (x.concept == "us-gaap:NetCashProvidedByUsedInOperatingActivities"
                                        and x.end == ENDS[0])]  # fmt: skip
    rows = foot(items)
    gap = rows[rows.status == "missing_input"]
    assert gap.statement.tolist() == ["cash_flow"]
    assert "not tagged for the expected period 2023-01-01..2023-12-31" in gap.detail.iloc[0]


def test_inline_anchors_must_share_the_statement_table():
    moved = [Fact(x.concept, x.value, x.decimals, x.start, x.end, x.unit, x.dims, x.nil, "/html/body/table[7]",
                  x.shown) if x.concept == "us-gaap:Assets" and x.end == ENDS[1] else x for x in facts()]  # fmt: skip
    rows = foot(moved)
    gap = rows[rows.status == "missing_input"]
    assert "us-gaap:Assets for 2024-12-31 is not in the statement's table" in gap.detail.iloc[0]
    assert rows[(rows.statement == "balance_sheet") & (rows.end == ENDS[1])].status.eq("not_presented").all()
    assert status(foot(facts(inline=False)), "balance_sheet").count("missing_input") == 2  # caption unconfirmed


@pytest.mark.parametrize(("shown", "ok"), [("", True), ("—", True), ("-", True), ("0", False), (None, False)])
def test_a_nil_caption_counts_only_when_shown_blank(shown, ok):
    items = [Fact(x.concept, x.value, x.decimals, x.start, x.end, x.unit, x.dims, x.nil, x.table, shown)
             if x.concept == "us-gaap:CommitmentsAndContingencies" else x for x in facts()]  # fmt: skip
    rows = foot(items)
    want = "pass" if ok else "missing_input"
    assert rows[rows.total == "us-gaap:LiabilitiesAndStockholdersEquity"].status.eq(want).all()


def test_a_nil_line_off_the_caption_list_stays_missing_input():
    rows = foot(facts(), captions=frozenset())
    gap = rows[rows.total == "us-gaap:LiabilitiesAndStockholdersEquity"]
    assert gap.status.eq("missing_input").all() and gap.detail.str.contains("nil").all()


def test_a_caption_with_an_amount_is_summed_and_a_nil_amount_line_is_not_excused():
    items = [f("us-gaap:CommitmentsAndContingencies", x.end, 0, x.table, shown="0")
             if x.concept == "us-gaap:CommitmentsAndContingencies" else x for x in facts()]  # fmt: skip
    assert status(foot(items), "balance_sheet") == ["pass"] * 4
    items = [f("us-gaap:Cash", x.end, None, x.table, nil=True, shown="")
             if x.concept == "us-gaap:Cash" else x for x in facts()]  # fmt: skip
    assert status(foot(items), "balance_sheet").count("missing_input") == 2


def test_the_reviewed_caption_list(tmp_path):
    assert footing.load_nil_captions() == frozenset({"us-gaap:CommitmentsAndContingencies"})
    bad = tmp_path / "c.csv"
    bad.write_text("concept,reason,author,approved_by\nus-gaap:Cash,x,claude,\n")
    with pytest.raises(ValueError, match="approved_by"):
        footing.load_nil_captions(bad)


def judged(end: date, ok: bool = True, rows=None) -> gate.Year:
    y = gate.Year(Path(f"{end}.zip"), f"x-{end}.htm", end, "pass" if ok else "blocked", [] if ok else ["fail x"])
    y.rows = rows
    return y


def test_an_issuer_is_admitted_on_three_distinct_passing_years():
    assert gate.Issuer("a", [judged(e) for e in ENDS], []).status == "pass"
    assert gate.Issuer("b", [judged(ENDS[0]), judged(ENDS[1]), judged(ENDS[2], ok=False)], []).status == "fail"
    assert gate.Issuer("c", [judged(ENDS[2]), judged(ENDS[2]), judged(ENDS[1])], []).status == "fail"  # one year twice
    assert gate.Issuer("d", [judged(e) for e in ENDS], ["x"]).status == "review"


def test_conflicting_comparatives_are_found():
    def rows(value):
        return pd.DataFrame([["balance_sheet", BS, "us-gaap:Assets", None, ENDS[1], "iso4217:USD", Decimal(value),
                              None, None, None, "pass", ""]], columns=footing.COLUMNS)  # fmt: skip

    same = gate.conflicts([judged(ENDS[1], rows=rows(5)), judged(ENDS[2], rows=rows(5))])
    differ = gate.conflicts([judged(ENDS[1], rows=rows(5)), judged(ENDS[2], rows=rows(6))])
    assert same == [] and len(differ) == 1
    assert differ[0] == "us-gaap:Assets 2024-12-31 iso4217:USD: 5 in x-2024-12-31.htm; 6 in x-2025-12-31.htm"


def test_gate_over_a_snapshot_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(footing, "REQUIRED_YEARS", dict.fromkeys(footing.REQUIRED_YEARS, 1))
    cache, manifest = fx.snapshot(tmp_path)
    filing_zip(tmp_path, company="abc")
    from test_footing import edit

    blocked = filing_zip(tmp_path, edit(fx.Spec(), "us-gaap:Cash", drop=True), company="def")
    bad = filing_zip(tmp_path, company="xyz")
    with bad.open("ab") as fh:
        fh.write(b"x")
    issuers = {i.name: i for i in gate.gate(tmp_path / "raw", cache, manifest)}
    assert issuers["abc"].years[0].status == "pass" and issuers["abc"].passing_years == [date(2025, 12, 31)]
    assert issuers["abc"].status == "fail"  # one year is not three
    assert issuers["xyz"].years[0].status == "refused"
    assert issuers["def"].years[0].status == "blocked"
    assert any(b.startswith("missing_input balance_sheet us-gaap:Assets") for b in issuers["def"].years[0].blocking)
    monkeypatch.setattr(gate, "YEARS_TO_ADMIT", 1)
    base = ["qa", "gate", "--folder", str(tmp_path / "raw"), "--cache", str(cache), "--manifest", str(manifest)]
    assert cli.main(base) == cli.EXIT_QA_FAILED
    out = capsys.readouterr().out
    assert "abc: pass (1 of 1 years pass: 2025-12-31)" in out and "1 of 3 issuers admitted: abc" in out
    assert "refused:" in out
    bad.unlink()
    blocked.unlink()
    (tmp_path / "raw" / "def" / "MANIFEST.json").unlink()
    (tmp_path / "raw" / "xyz" / "MANIFEST.json").unlink()
    assert cli.main(base) == 0
    assert cli.main(["qa", "gate", "--folder", str(tmp_path / "none")]) == cli.EXIT_NOT_FOUND
