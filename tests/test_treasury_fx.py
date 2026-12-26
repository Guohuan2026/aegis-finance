"""Slice 4d: currency translation sensitivity on revenue (Codex OOO; D-152)."""

from __future__ import annotations

import argparse
import csv
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from aegis import cli
from aegis.treasury import fx as tfx
from aegis.treasury import inputs as tin
from aegis.xbrl.filing import Fact, Filing
from tests.test_treasury_funding import END, START, M, extract, val
from tests.test_treasury_inputs import universe  # noqa: F401 (the faked gate fixture)

REV = "us-gaap:revenue"  # the concept the funding helper gives 4a's revenue value


def geo_fact(member, amount, concept=REV, start=START, end=END, unit="iso4217:USD", entity="0000000042",
             axis=tfx.AXIS, decimals=-6):  # fmt: skip
    return Fact(concept, Decimal(amount) * M, decimals, start, end, unit, ((axis, member),), entity=entity)


def filing(*facts):
    return Filing(Path("."), "x", list(facts), [], {}, {})


def money(r, name):
    x = r[name]
    return None if x.value is None else x.value / M


def run(*facts, got=None):
    got = got or extract()  # revenue 3650
    return tfx.fx(got, tfx.geography(filing(*facts), got))


def test_foreign_revenue_is_revenue_less_the_us_member():
    r = run(geo_fact(tfx.US, 2650))
    assert money(r, "foreign_revenue") == 1000 and r["foreign_share"].value == Decimal(1000) / 3650
    assert money(r, "revenue_change_-10pct") == -100 and money(r, "revenue_change_-20pct") == -200
    assert money(r, "revenue_change_+10pct") == 100 and r["revenue_change_-10pct"].proxy
    assert r["revenue_change_share_-10pct"].value == Decimal(-100) / 3650
    assert "USD per unit of foreign currency down 10%" in r["revenue_change_-10pct"].source


def test_the_non_us_member_alone_and_both_members_agreeing():
    alone = run(geo_fact(tfx.NON_US, 400))
    assert money(alone, "foreign_revenue") == 400 and tfx.NON_US in alone["foreign_revenue"].source
    both = run(geo_fact(tfx.US, 2650), geo_fact(tfx.NON_US, 1000))
    assert money(both, "foreign_revenue") == 1000 and "agreeing" in both["foreign_revenue"].source


def test_us_and_non_us_members_that_disagree_are_a_conflict():
    r = run(geo_fact(tfx.US, 2650), geo_fact(tfx.NON_US, 600), geo_fact("country:DE", 400))
    assert r["foreign_revenue"].value is None and r["foreign_revenue"].why.startswith("conflict")
    assert r["revenue_change_-10pct"].value is None and r["foreign_share"].value is None
    within = run(geo_fact(tfx.US, "2650.2", decimals=-5), geo_fact(tfx.NON_US, "999.9", decimals=-5))
    assert within["foreign_revenue"].available  # 0.1 apart: within the facts' rounding


def test_a_member_tagged_twice_gives_its_most_precise_value_in_either_order():
    table, text = geo_fact(tfx.US, 2650), geo_fact(tfx.US, 2700, decimals=-8)  # 2,650 million, and 2.7 billion
    for facts in ((table, text), (text, table)):
        assert money(run(*facts), "foreign_revenue") == 1000
        assert tfx.geography(filing(*facts), extract()).members == {tfx.US: (2650 * M, -6)}
    exact = geo_fact(tfx.US, 2650, decimals=None)
    assert tfx.geography(filing(table, exact), extract()).members == {tfx.US: (2650 * M, None)}


@pytest.mark.parametrize("member", [tfx.US, tfx.NON_US])
def test_a_member_whose_facts_disagree_leaves_no_foreign_revenue(member):
    one, two = geo_fact(member, 1000), geo_fact(member, 1200)
    good = geo_fact(tfx.NON_US if member == tfx.US else tfx.US, 2000)
    for facts in ((one, two), (two, one), (one, two, good)):
        r = run(*facts)
        assert r["foreign_revenue"].value is None and r["revenue_change_-10pct"].value is None
        assert f"{member} (revenue): duplicate facts disagree" in r["foreign_revenue"].why
    facts = geo_fact("country:DE", 100), geo_fact("country:DE", 200), geo_fact(tfx.US, 2650)
    assert "country:DE" in tfx.geography(filing(*facts), extract()).conflicts
    assert money(run(*facts), "foreign_revenue") == 1000  # a region is not used, so its conflict changes nothing


@pytest.mark.parametrize("member", [tfx.US, tfx.NON_US])
def test_a_nil_fact_leaves_its_member_without_a_value(member):
    number, other = geo_fact(member, 1000), geo_fact(tfx.NON_US if member == tfx.US else tfx.US, 2650)
    nil = replace(number, value=None, nil=True)
    for facts in ((number, nil), (nil, number), (nil,), (nil, other)):
        r = run(*facts)
        assert r["foreign_revenue"].value is None and r["foreign_share"].value is None
        assert f"{member} (revenue): no usable value (nil or not convertible)" in r["foreign_revenue"].why
    elsewhere = replace(nil, concept="us-gaap:Revenues")
    assert tfx.geography(filing(elsewhere), extract()) == tfx.Geography(REV, {})  # nil on another concept: nothing


def test_regions_and_partial_members_are_never_used_as_bounds():
    region = run(geo_fact("srt:NorthAmericaMember", 3000), geo_fact("srt:EuropeMember", 650))
    assert region["foreign_revenue"].value is None and "straddle" in region["foreign_revenue"].why
    none = run()
    assert none["foreign_revenue"].value is None and "no geographic revenue member" in none["foreign_revenue"].why


def test_only_matching_facts_count():
    other = run(geo_fact(tfx.US, 2650, concept="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"))
    assert other["foreign_revenue"].value is None and "members exist only on" in other["foreign_revenue"].why
    for fact in (geo_fact(tfx.US, 2650, entity="0000000099"), geo_fact(tfx.US, 2650, unit="iso4217:EUR"),
                 geo_fact(tfx.US, 2650, start=date(2025, 7, 1)),
                 geo_fact(tfx.US, 2650, axis="us-gaap:SegmentsAxis")):  # fmt: skip
        assert run(fact)["foreign_revenue"].value is None
    two_axes = Fact(REV, 2650 * M, -6, START, END, "iso4217:USD",
                    ((tfx.AXIS, tfx.US), ("srt:ProductOrServiceAxis", "x:Member")), entity="0000000042")  # fmt: skip
    assert run(two_axes)["foreign_revenue"].value is None


def test_out_of_range_results_are_flagged():
    above = run(geo_fact(tfx.US, 4000))  # US above total revenue: foreign would be negative
    assert above["foreign_revenue"].value is None and "out of range" in above["foreign_revenue"].why
    big = run(geo_fact(tfx.NON_US, 5000))
    assert big["foreign_revenue"].value is None and "out of range" in big["foreign_revenue"].why


def test_unusable_revenue_leaves_everything_unavailable():
    got = extract(val("revenue", None, "unmapped"))
    r = tfx.fx(got, tfx.geography(filing(geo_fact(tfx.US, 2650)), got))
    assert r["revenue"].value is None and r["foreign_revenue"].value is None and "revenue: unmapped" in r[
        "foreign_revenue"].why  # fmt: skip
    assert tfx.geography(filing(), got) is None


def test_revenue_only_nothing_set_beside_earnings():
    names = set(run(geo_fact(tfx.US, 2650)).figures)
    assert not any("operating" in n for n in names)


def test_csv_rows_carry_label_source_and_reason():
    got = extract()
    rows = tfx.csv_rows(42, "EXAMPLE", got, tfx.fx(got, tfx.geography(filing(geo_fact(tfx.US, 2650)), got)))
    by = {r["figure"]: r for r in rows}
    assert set(by["foreign_revenue"]) == set(tfx.CSV_FIELDS) and by["foreign_revenue"]["label"] == tfx.LABEL
    assert by["foreign_revenue"]["value"] == "1000000000" and "country:US 2650000000" in by["foreign_revenue"]["source"]
    assert by["revenue_change_-10pct"]["value"] == "-100000000" and by["revenue_change_-10pct"]["proxy"] == "yes"
    assert by["foreign_share"]["value"] == "0.2740"


def test_the_command_over_the_universe_and_its_refusal(monkeypatch, tmp_path, capsys):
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
        also(42, filing(geo_fact(tfx.US, 2650)), got)
        return Outcome(), [(3, choice, got)]

    monkeypatch.setattr(cli, "_treasury_universe", fake)
    out = tmp_path / "fx.csv"
    assert cli.main(["treasury", "fx", "--write", str(out)]) == 0
    text = capsys.readouterr().out
    assert "illustrative proxy" in text and "EXAMPLE CORP" in text and "1,000.0" in text
    rows = list(csv.DictReader(out.open()))
    assert next(r for r in rows if r["figure"] == "foreign_revenue")["value"] == "1000000000"
    monkeypatch.setattr(cli, "_treasury_universe", lambda *a, **k: (cli.EXIT_QA_FAILED, None))
    assert cli.main(["treasury", "fx"]) == cli.EXIT_QA_FAILED


@pytest.mark.usefixtures("universe")
def test_the_real_universe_loop_feeds_geography():
    seen = {}
    args = argparse.Namespace(map=tin.MAP, as_of=date(2026, 11, 28), ranked=Path("r"), approvals=Path("a"),
                              raw=Path("data/raw/sec"), cache=Path("c"), manifest=Path("m"), defects=Path("d"),
                              reviews=Path("v"))  # fmt: skip
    _, results = cli._treasury_universe(args, tin.read_map(args.map), tin.APPROVED_MAP_SHA256, True,
                                        also=lambda cik, f, got: seen.update({cik: tfx.geography(f, got)}))  # fmt: skip
    assert list(seen) == [42] and len(results) == 1


HSY = Path("data/raw/sec/2026-12-14-2/hsy") / (
    "Archives__edgar__data__47111__000162828026008586__0001628280-26-008586-xbrl.zip"
)


@pytest.mark.skipif(not HSY.exists(), reason="the raw SEC snapshot is not present")
def test_hershey_fy2025_reference(tmp_path):
    out = tmp_path / "hsy.csv"
    assert cli.main(["treasury", "fx", "--zip", str(HSY), "--write", str(out)]) == 0
    by = {r["figure"]: r for r in csv.DictReader(out.open())}
    assert by["revenue"]["value"] == "11692576000"
    assert by["foreign_revenue"]["value"] == "1440933000"  # = the non-US member, agreeing with revenue less US
    assert "agreeing with us-gaap:NonUsMember" in by["foreign_revenue"]["source"]
    assert by["revenue_change_-10pct"]["value"] == "-144093300"
