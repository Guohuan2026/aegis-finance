"""Issuer-neutral footing (D-127): a total foots by the filer's own calculation arcs or it does not pass."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest
import xbrl_fixture as fx

from aegis import cli
from aegis.qa import footing
from aegis.xbrl import filing, taxonomy

PAIRS = footing.load_pairs()


@pytest.fixture(autouse=True)
def one_year_fixtures(monkeypatch):
    """The synthetic filings carry one fiscal year; the Reg S-X year counts are tested in test_issuer_gate.py."""
    monkeypatch.setattr(footing, "REQUIRED_YEARS", dict.fromkeys(footing.REQUIRED_YEARS, 1))


def run(tmp_path, spec=None, pairs=PAIRS):
    cache, manifest = fx.snapshot(tmp_path)
    loaded = filing.load(fx.write(tmp_path / "filing", spec), cache, manifest)
    return footing.foot(loaded, pairs)


@pytest.mark.parametrize("order", ["the reader's own set", "backwards"])
def test_facts_are_read_in_the_order_of_the_document(tmp_path, monkeypatch, order):
    """Arelle keeps the facts in a set, so their order changed from run to run (D-238). An amount tagged twice, as 1,000
    thousand and as 1.000 million, then gave one text in one run and the other text in the next."""
    spec = fx.Spec()
    spec.facts.insert(1, ("us-gaap:Assets", "2025-12-31", "1000000.000", "-3", ""))
    spec.facts.append(("us-gaap:Cash", "2025-12-31", "900000", "-3", ""))
    load = filing.arelle_load

    def backwards(entry, cache):
        model, messages, close = load(entry, cache)
        model.factsInInstance = sorted(model.factsInInstance, key=lambda f: -f.objectIndex)
        return model, messages, close

    if order == "backwards":
        monkeypatch.setattr(filing, "arelle_load", backwards)
    cache, manifest = fx.snapshot(tmp_path)
    got = filing.load(fx.write(tmp_path / "filing", spec), cache, manifest)
    assert [(f.concept, str(f.value)) for f in got.facts] == [(concept, value) for concept, _, value, *_ in spec.facts]
    idx, at = footing._Index(got, {}), (None, date(2025, 12, 31))
    assert str(idx.plain_value("us-gaap:Assets", at, "iso4217:USD").point) == "1000000"
    assert idx.plain_value("us-gaap:Cash", at, "iso4217:USD") == "duplicate facts disagree: 700000, 900000"


def row(result, total):
    rows = result[result.total == total]
    assert len(rows) == 1, rows
    return rows.iloc[0]


def edit(spec, concept, value=None, decimals=None, member=None, drop=False):
    """The spec with one fact changed (value/decimals) or dropped, matched by concept and member."""
    out = []
    for c, p, v, d, m in spec.facts:
        if c == concept and (member is None or m == member):
            if drop:
                continue
            out.append((c, p, v if value is None else value, d if decimals is None else decimals, m))
        else:
            out.append((c, p, v, d, m))
    spec.facts = out
    return spec


def test_the_synthetic_filing_foots_with_the_share_classes_summed(tmp_path):
    result = run(tmp_path)
    assert list(result.status) == ["pass", "pass", "pass"]
    bs = row(result, "us-gaap:Assets")
    assert bs.computed == Decimal(1000000) and bs.residual == 0
    assert bs.detail == (
        "us-gaap:CommonStockValue = sum of 2 members of us-gaap:StatementClassOfStockAxis, "
        "complete by us-gaap:CommonStockSharesIssued"
    )
    assert row(result, "us-gaap:NetIncomeLoss").computed == Decimal(300000)  # the cost line is subtracted


def test_a_residual_inside_the_rounding_intervals_passes_and_one_outside_fails(tmp_path):
    # Assets 1,002,000 (+-500) against 700,000 + 200,000 + 100,000 (each +-500): the intervals just touch
    edge = run(tmp_path / "a", edit(fx.Spec(), "us-gaap:Assets", "1002000"))
    assert row(edge, "us-gaap:Assets").status == "pass"
    assert row(edge, "us-gaap:Assets").tolerance == Decimal(2000)
    over = run(tmp_path / "b", edit(fx.Spec(), "us-gaap:Assets", "1002001", "0"))
    assert row(over, "us-gaap:Assets").status == "fail"
    assert row(over, "us-gaap:Assets").residual == Decimal(-2001)


def test_an_untagged_line_is_missing_input_never_zero(tmp_path):
    # Without the cash line the remaining lines (300,000) would never foot to 1,000,000; with cash read as zero
    # the check would fail for the wrong reason. It must name the line instead.
    result = run(tmp_path, edit(fx.Spec(), "us-gaap:Cash", drop=True))
    got = row(result, "us-gaap:Assets")
    assert got.status == "missing_input" and got.computed is None
    assert "us-gaap:Cash (not tagged)" in got.detail


def test_a_nil_line_is_missing_input(tmp_path):
    spec = fx.Spec()
    spec.facts = [(c, p, None if c == "us-gaap:CostOfRevenue" else v, d, m) for c, p, v, d, m in spec.facts]
    result = run(tmp_path / "nil", spec)
    got = row(result, "us-gaap:NetIncomeLoss")
    assert got.status == "missing_input" and "no usable value" in got.detail


def test_members_are_not_summed_for_a_pair_off_the_list(tmp_path):
    got = row(run(tmp_path, pairs={}), "us-gaap:Assets")
    assert got.status == "missing_input"
    assert "a pair not on the member-sum list" in got.detail


def test_the_cover_page_only_corroborates_the_share_classes(tmp_path):
    spec = edit(fx.Spec(), "dei:EntityCommonStockSharesOutstanding", member="CommonClassBMember", drop=True)
    got = row(run(tmp_path, spec), "us-gaap:Assets")
    assert got.status == "pass"
    assert got.detail.endswith(
        "(the cover page's dei:EntityCommonStockSharesOutstanding names us-gaap:CommonClassAMember)"
    )


def test_members_need_the_dated_disclosure_to_name_them_and_add_to_its_total(tmp_path):
    other = edit(fx.Spec(), "us-gaap:CommonStockSharesIssued", member="CommonClassBMember", drop=True)
    got = row(run(tmp_path / "o", other), "us-gaap:Assets")
    assert got.status == "missing_input"
    assert "differ from those us-gaap:CommonStockSharesIssued reports at 2025-12-31" in got.detail
    short = edit(fx.Spec(), "us-gaap:CommonStockSharesIssued", value="80", member="")
    got = row(run(tmp_path / "s", short), "us-gaap:Assets")
    assert "does not add to its total at 2025-12-31" in got.detail
    untotalled = edit(fx.Spec(), "us-gaap:CommonStockSharesIssued", member="", drop=True)
    assert (
        "no single us-gaap:CommonStockSharesIssued total"
        in row(run(tmp_path / "u", untotalled), "us-gaap:Assets").detail
    )


def test_members_are_not_summed_when_nested_or_one_is_missing(tmp_path):
    nested = fx.Spec()
    nested.nested = True
    assert "does not list a flat member set" in row(run(tmp_path / "n", nested), "us-gaap:Assets").detail
    gap = edit(fx.Spec(), "us-gaap:CommonStockValue", member="CommonClassBMember", drop=True)
    assert "no value for member" in row(run(tmp_path / "g", gap), "us-gaap:Assets").detail


def test_duplicates_are_intersected_and_disagreeing_ones_refused(tmp_path):
    agree = fx.Spec()
    agree.facts.append(("us-gaap:Cash", "2025-12-31", "700123", "0", ""))  # inside 700,000 +- 500
    got = row(run(tmp_path / "a", agree), "us-gaap:Assets")
    assert got.status == "pass"
    clash = fx.Spec()
    clash.facts.append(("us-gaap:Cash", "2025-12-31", "702000", "-3", ""))  # 701,500+ vs 700,500-: no overlap
    got = row(run(tmp_path / "c", clash), "us-gaap:Assets")
    assert got.status == "missing_input" and "duplicate facts disagree" in got.detail


def test_periods_the_statement_does_not_present_are_not_presented_and_never_a_pass(tmp_path):
    spec = fx.Spec()
    spec.calc["BS"].append(("StockholdersEquity", "CommonStockValue", 1))
    spec.facts += [
        ("us-gaap:StockholdersEquity", "2025-12-31", "300000", "-3", ""),
        ("us-gaap:StockholdersEquity", "2024-12-31", "280000", "-3", ""),
    ]  # an opening balance elsewhere
    result = run(tmp_path, spec)
    equity = result[result.total == "us-gaap:StockholdersEquity"]
    equity = equity.set_index(equity.end.astype(str))
    assert equity.loc["2025-12-31"].status == "pass"
    assert equity.loc["2024-12-31"].status == "not_presented" and equity.loc["2024-12-31"].computed is None


def test_inside_a_presented_period_a_total_with_no_line_tagged_is_missing_input(tmp_path):
    spec = edit(edit(fx.Spec(), "us-gaap:Cash", drop=True), "us-gaap:CommonStockValue", drop=True)
    got = row(run(tmp_path, spec), "us-gaap:Assets")
    assert got.status == "missing_input"
    assert got.detail == "missing: us-gaap:Cash (not tagged); us-gaap:CommonStockValue (not tagged)"


def test_statements_need_their_title_and_their_anchor(tmp_path):
    no_anchor = fx.Spec()
    no_anchor.calc["BS"] = [("Liabilities", "Cash", 1)]  # titled a balance sheet, but total assets is not a line
    no_anchor.facts.append(("us-gaap:Liabilities", "2025-12-31", "700000", "-3", ""))
    result = run(tmp_path / "a", no_anchor)
    got = result[result.statement == "balance_sheet"].iloc[0]
    assert got.status == "missing_input" and got.detail == "no anchored statement role"
    two = fx.Spec()
    two.roles["BS2"] = "0000005 - Statement - Consolidated Balance Sheets (Restated)"
    two.calc["BS2"] = list(two.calc["BS"])
    got = run(tmp_path / "b", two)
    assert got[got.statement == "balance_sheet"].iloc[0].detail.startswith("2 candidate roles")
    paren = fx.Spec()
    paren.roles["BSP"] = "0000006 - Statement - Consolidated Balance Sheets (Parenthetical)"
    paren.calc["BSP"] = list(paren.calc["BS"])
    assert list(run(tmp_path / "c", paren).status) == ["pass", "pass", "pass"]


def test_an_empty_calculation_network_cannot_pass(tmp_path):
    spec = fx.Spec()
    spec.calc = {"IS": spec.calc["IS"], "CF": spec.calc["CF"]}
    result = run(tmp_path, spec)
    got = result[result.statement == "balance_sheet"].iloc[0]
    assert got.status == "missing_input" and got.detail == "no anchored statement role"


def test_a_separate_comprehensive_income_statement_is_not_the_income_statement(tmp_path):
    spec = fx.Spec()
    spec.roles["OCI"] = "0000007 - Statement - Consolidated Statements of Comprehensive Income"
    spec.calc["OCI"] = list(spec.calc["IS"])
    result = run(tmp_path / "a", spec)
    assert set(result[result.statement == "income_statement"].role) == {"http://example.com/role/IS"}
    combined = fx.Spec()
    combined.roles["IS"] = "0000003 - Statement - Consolidated Statements of Income and Comprehensive Income"
    assert row(run(tmp_path / "b", combined), "us-gaap:NetIncomeLoss").status == "pass"


def test_the_taxonomy_snapshot_refuses_missing_changed_and_unrecorded_files(tmp_path):
    cache, manifest = fx.snapshot(tmp_path)
    assert taxonomy.verify(cache, manifest) == []
    (cache / "extra.xsd").write_text("<x/>")
    assert [p.kind for p in taxonomy.verify(cache, manifest)] == ["unrecorded"]
    (cache / "extra.xsd").unlink()
    (cache / "placeholder.txt").write_text("changed\n")
    assert [p.kind for p in taxonomy.verify(cache, manifest)] == ["changed"]
    (cache / "placeholder.txt").unlink()
    assert [p.kind for p in taxonomy.verify(cache, manifest)] == ["missing"]
    assert [p.kind for p in taxonomy.verify(cache, tmp_path / "none.json")] == ["no_manifest"]
    with pytest.raises(filing.FilingRefused, match="taxonomy snapshot does not match"):
        filing.load(fx.write(tmp_path / "filing"), cache, manifest)


def test_a_filing_that_imports_an_unavailable_schema_is_refused(tmp_path):
    spec = fx.Spec()
    spec.extra_import = "https://xbrl.example.com/not-in-the-snapshot.xsd"
    cache, manifest = fx.snapshot(tmp_path)
    with pytest.raises(filing.FilingRefused, match="not read whole offline"):
        filing.load(fx.write(tmp_path / "filing", spec), cache, manifest)


def test_cli_exit_codes(tmp_path, capsys):
    cache, manifest = fx.snapshot(tmp_path)
    good = fx.write(tmp_path / "good")
    base = ["--cache", str(cache), "--manifest", str(manifest)]
    assert cli.main(["qa", "filing", "--folder", str(good), *base]) == 0
    assert "balance_sheet: 1 pass" in capsys.readouterr().out
    bad = fx.write(tmp_path / "bad", edit(fx.Spec(), "us-gaap:Cash", drop=True))
    assert cli.main(["qa", "filing", "--folder", str(bad), *base]) == cli.EXIT_QA_FAILED
    assert "missing_input us-gaap:Assets 2025-12-31 missing: us-gaap:Cash (not tagged)" in capsys.readouterr().out
    (cache / "placeholder.txt").write_text("changed\n")
    assert cli.main(["qa", "filing", "--folder", str(good), *base]) == cli.EXIT_NOT_FOUND
    assert cli.main(["qa", "taxonomy", *base]) == cli.EXIT_QA_FAILED
    assert cli.main(["qa", "taxonomy", "--record", *base]) == 0
    assert cli.main(["qa", "taxonomy", *base]) == 0
    assert json.loads(manifest.read_text())["files"]["placeholder.txt"]["bytes"] == 8


def test_the_member_sum_list_is_the_reviewed_one():
    assert set(PAIRS) == {("us-gaap:CommonStockValue", "us-gaap:StatementClassOfStockAxis")}
    pair = PAIRS[("us-gaap:CommonStockValue", "us-gaap:StatementClassOfStockAxis")]
    assert (pair.verify_with, pair.corroborate_with) == (
        "us-gaap:CommonStockSharesIssued",
        "dei:EntityCommonStockSharesOutstanding",
    )


def test_conflicting_member_disclosures_and_extra_tagged_members_are_refused(tmp_path):
    """Two different issued-share values for one class are refused, never one overwriting the other, and a stock-value
    member the statement does not list stops the sum (Codex BAB3; D-219)."""
    clash = fx.Spec()
    clash.facts.append(("us-gaap:CommonStockSharesIssued", "2025-12-31", "61", "INF", "CommonClassAMember"))
    got = row(run(tmp_path / "c", clash), "us-gaap:Assets")
    assert got.status == "missing_input" and "conflicting values for member us-gaap:CommonClassAMember" in got.detail
    same = fx.Spec()
    same.facts.append(("us-gaap:CommonStockSharesIssued", "2025-12-31", "60", "INF", "CommonClassAMember"))
    assert row(run(tmp_path / "s", same), "us-gaap:Assets").status == "pass"  # an exact repeat is not a conflict
    extra = edit(fx.Spec(), "us-gaap:CommonStockSharesIssued", member="CommonClassBMember", drop=True)
    extra = edit(extra, "us-gaap:CommonStockSharesIssued", value="60", member="")
    extra.members = {"BS": ["CommonClassAMember"]}
    got = row(run(tmp_path / "e", extra), "us-gaap:Assets")
    assert got.status == "missing_input"
    assert "also tagged for members of us-gaap:StatementClassOfStockAxis the statement does not list" in got.detail
