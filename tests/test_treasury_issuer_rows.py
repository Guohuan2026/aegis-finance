"""Slice 5d-ii: issuer-scoped treasury rows and the corrected debt family (D-161, Codex XXX); synthetic filings,
plus Hershey unchanged."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from aegis import cli
from aegis.treasury import funding as tfu
from aegis.treasury import inputs as tin
from aegis.xbrl.filing import Fact, Filing
from tests.test_treasury_inputs import END, FY, HSY_ZIP, PRIOR, fact, make

ACC = "0000000042-26-000001"
HEADER = ",".join(tin.ISSUER_ROW_FIELDS)


def rows_file(tmp_path: Path, *lines: str) -> Path:
    p = tmp_path / "rows.csv"
    p.write_text(HEADER + "\n" + "".join(line + "\n" for line in lines))
    return p


def rows(tmp_path, *lines):
    return tin.read_issuer_rows(rows_file(tmp_path, *lines), tin.read_map())


def run(filing: Filing, issuer_rows, accession=ACC, cik=42) -> tin.Extract:
    return tin.extract(filing, tin.read_map(), cik=cik, accession=accession, map_digest="d", issuer_rows=issuer_rows)


def da_filing(extra_cf=(), facts=(), calc=None) -> Filing:
    f = make(
        cf=["Depreciation", "AmortizationOfIntangibleAssets", *extra_cf, "NetCashProvidedByUsedInOperatingActivities"],
        facts=[fact("Depreciation", FY, 40, caption="Depreciation"),
               fact("AmortizationOfIntangibleAssets", FY, 60, caption="Amortization of intangible assets"), *facts],
    )  # fmt: skip
    if calc:
        f.calculation["r/cf"] = f.calculation["r/cf"] + calc
    return f


SUM = (
    f"C1,42,{ACC},depreciation_and_amortization,us-gaap:Depreciation + us-gaap:AmortizationOfIntangibleAssets,direct,x"
)


# the approved file


def test_the_approved_rows_are_pinned_and_cover_only_reviewed_issuers():
    assert tin.issuer_rows_sha256() == tin.APPROVED_ISSUER_ROWS_SHA256
    assert tin.map_sha256() == tin.APPROVED_MAP_SHA256
    got = tin.read_issuer_rows(tin.ISSUER_ROWS, tin.read_map())
    assert {r.candidate for r in got} == {"C1", "C3", "C4", "C5", "C6", "C7", "C8", "C9", "C10", "C11", "C14"}
    assert 47111 not in {r.cik for r in got}  # Hershey untouched
    assert all(len(r.accessions) == 2 for r in got)  # the latest and previous 10-K the package reviewed
    by = {(r.candidate, r.cik): r.use for r in got}
    assert by[("C5", 105634)] == "direct" and by[("C5", 93410)] == by[("C5", 15615)] == "descriptive"
    assert {r.use for r in got if r.candidate in ("C4", "C6", "C14")} == {"descriptive"}


@pytest.mark.parametrize(
    ("line", "why"),
    [
        (f"X1,42,{ACC},capex,us-gaap:Foo,direct,x", "candidate must be"),
        ("C1,42,,capex,us-gaap:Foo,direct,x", "accessions must be"),
        (f"C1,42,{ACC},nonsense,us-gaap:Foo,direct,x", "not a statement measure"),
        (f"C1,42,{ACC},maturity_year_1,us-gaap:Foo,direct,x", "not a statement measure"),
        (f"C1,42,{ACC},capex,us-gaap:PaymentsToAcquirePropertyPlantAndEquipment,direct,x", "already gives"),
        (f"C1,42,{ACC},capex,us-gaap:Foo + us-gaap:Foo,direct,x", "distinct"),
        (f"C1,42,{ACC},capex,us-gaap:Foo,maybe,x", "direct or descriptive"),
        (f"C1,42,{ACC},capex,us-gaap:Foo,direct, ", "reason is empty"),
    ],
)
def test_the_rows_file_is_checked(tmp_path, line, why):
    with pytest.raises(ValueError, match=why):
        rows(tmp_path, line)


def test_one_row_per_issuer_and_measure_and_the_header(tmp_path):
    with pytest.raises(ValueError, match="one row per issuer"):
        rows(tmp_path, f"C1,42,{ACC},capex,us-gaap:Foo,direct,x", f"C2,42,{ACC},capex,us-gaap:Bar,direct,y")
    (tmp_path / "bad.csv").write_text("candidate,cik\n")
    with pytest.raises(ValueError, match="header must be"):
        tin.read_issuer_rows(tmp_path / "bad.csv", tin.read_map())


# applying a row


def capex_filing():
    return make(cf=["PaymentsToAcquireProductiveAssets", "NetCashProvidedByUsedInOperatingActivities"],
                facts=[fact("PaymentsToAcquireProductiveAssets", FY, 25, caption="Capital expenditures")])  # fmt: skip


def test_a_direct_row_fills_another_measure_and_is_usable(tmp_path):
    before = run(capex_filing(), ()).get("capex")
    assert before.status == "other_measure"
    v = run(
        capex_filing(), rows(tmp_path, f"C5,42,{ACC},capex,us-gaap:PaymentsToAcquireProductiveAssets,direct,y")
    ).get("capex")
    assert (v.status, v.value, v.concept) == ("issuer_row", Decimal(25), "us-gaap:PaymentsToAcquireProductiveAssets")
    assert v.detail.startswith("issuer row C5: y") and v.caption == "Capital expenditures"
    assert tfu._usable(v) and "statement" in tfu._src(v)


def test_a_descriptive_row_is_shown_but_never_usable(tmp_path):
    v = run(
        capex_filing(), rows(tmp_path, f"C5,42,{ACC},capex,us-gaap:PaymentsToAcquireProductiveAssets,descriptive,y")
    ).get("capex")
    assert (v.status, v.value) == ("descriptive", Decimal(25)) and not tfu._usable(v)
    got = run(
        capex_filing(), rows(tmp_path, f"C5,42,{ACC},capex,us-gaap:PaymentsToAcquireProductiveAssets,descriptive,y")
    )
    assert not tfu.funding(got)["capex"].available
    direct = run(
        capex_filing(), rows(tmp_path, f"C5,42,{ACC},capex,us-gaap:PaymentsToAcquireProductiveAssets,direct,y")
    )
    assert tfu.funding(direct)["capex"].value == Decimal(25)


@pytest.mark.parametrize(("accession", "cik"), [("0000000042-27-000001", 42), (ACC, 43)])
def test_a_row_touches_only_its_reviewed_filings(tmp_path, accession, cik):
    line = f"C5,42,{ACC},capex,us-gaap:PaymentsToAcquireProductiveAssets,direct,y"
    entity = f"{cik:010d}"
    f = make(cf=["PaymentsToAcquireProductiveAssets", "NetCashProvidedByUsedInOperatingActivities"],
             facts=[fact("PaymentsToAcquireProductiveAssets", FY, 25, entity=entity)])  # fmt: skip
    for x in f.facts:
        object.__setattr__(x, "entity", entity)
    assert run(f, rows(tmp_path, line), accession=accession, cik=cik).get("capex").status == "other_measure"


def test_a_row_never_fills_an_absent_measure(tmp_path):
    f = make(cf=["SomethingElse", "NetCashProvidedByUsedInOperatingActivities"], facts=[fact("SomethingElse", FY, 9)])
    v = run(f, rows(tmp_path, f"C5,42,{ACC},capex,us-gaap:SomethingElse,direct,y")).get("capex")
    assert v.status == "absent" and v.value is None


def test_a_row_whose_line_is_not_tagged_is_not_applied_and_says_why(tmp_path):
    f = make(cf=["PaymentsToAcquireProductiveAssets", "NetCashProvidedByUsedInOperatingActivities"])
    v = run(f, rows(tmp_path, f"C5,42,{ACC},capex,us-gaap:PaymentsToAcquireProductiveAssets,direct,y")).get("capex")
    assert v.status == "other_measure" and "issuer row C5 not applied" in v.detail and "not tagged" in v.detail


def test_a_negative_direct_value_of_a_positive_measure_is_flagged(tmp_path):
    f = make(cf=["PaymentsToAcquireProductiveAssets", "NetCashProvidedByUsedInOperatingActivities"],
             facts=[fact("PaymentsToAcquireProductiveAssets", FY, -25)])  # fmt: skip
    v = run(f, rows(tmp_path, f"C5,42,{ACC},capex,us-gaap:PaymentsToAcquireProductiveAssets,direct,y")).get("capex")
    assert v.status == "unexpected_sign" and not tfu._usable(v)


# sums (WWW2)


def test_an_exhaustive_sum_is_applied_and_labelled(tmp_path):
    v = run(da_filing(), rows(tmp_path, SUM)).get("depreciation_and_amortization")
    assert (v.status, v.value) == ("issuer_row", Decimal(100))
    assert v.concept == "us-gaap:Depreciation + us-gaap:AmortizationOfIntangibleAssets" and "(summed)" in v.detail


def test_a_third_family_line_blocks_the_sum(tmp_path):
    f = da_filing(extra_cf=["AmortizationOfFinancingCosts"], facts=[fact("AmortizationOfFinancingCosts", FY, 1)])
    v = run(f, rows(tmp_path, SUM)).get("depreciation_and_amortization")
    assert v.status == "unmapped" and "not exactly the summed set" in v.detail


def test_a_total_above_a_part_blocks_the_sum(tmp_path):
    calc = [("us-gaap:Depreciation", "us-gaap:AmortizationOfIntangibleAssets", Decimal(1))]
    v = run(da_filing(calc=calc), rows(tmp_path, SUM)).get("depreciation_and_amortization")
    assert v.status == "unmapped" and "calculation total of another" in v.detail
    deep = [
        ("us-gaap:Depreciation", "us-gaap:Mid", Decimal(1)),
        ("us-gaap:Mid", "us-gaap:AmortizationOfIntangibleAssets", Decimal(1)),
    ]
    assert (
        "calculation total"
        in run(da_filing(calc=deep), rows(tmp_path, SUM)).get("depreciation_and_amortization").detail
    )


def test_mixed_signs_or_a_missing_part_block_the_sum(tmp_path):
    f = make(cf=["Depreciation", "AmortizationOfIntangibleAssets", "NetCashProvidedByUsedInOperatingActivities"],
             facts=[fact("Depreciation", FY, 40), fact("AmortizationOfIntangibleAssets", FY, -60)])  # fmt: skip
    assert "differ in sign" in run(f, rows(tmp_path, SUM)).get("depreciation_and_amortization").detail
    g = make(cf=["Depreciation", "AmortizationOfIntangibleAssets", "NetCashProvidedByUsedInOperatingActivities"],
             facts=[fact("Depreciation", FY, 40)])  # fmt: skip
    assert "not tagged" in run(g, rows(tmp_path, SUM)).get("depreciation_and_amortization").detail


# the corrected debt family (C15)


def test_a_receivable_is_never_read_as_current_debt():
    f = make(bs=["AccountsNotesAndLoansReceivableNetCurrent", "Assets"],
             facts=[fact("AccountsNotesAndLoansReceivableNetCurrent", END, 5),
                    fact("AccountsNotesAndLoansReceivableNetCurrent", PRIOR, 4)])  # fmt: skip
    got = run(f, ())
    for m in ("current_long_term_debt", "current_long_term_debt_and_leases", "debt_current"):
        assert got.get(m).status == "absent", m
    assert got.get("receivables_broad").status == "reported"
    g = make(bs=["NotesPayableCurrent", "Assets"], facts=[fact("NotesPayableCurrent", END, 5)])
    assert run(g, ()).get("debt_current").status == "unmapped"  # a real debt line still matches the family


# the CLI and Hershey


def test_an_unapproved_rows_file_is_refused(tmp_path, monkeypatch, capsys):
    bad = tmp_path / "rows.csv"
    bad.write_text(tin.ISSUER_ROWS.read_text() + "\n")
    monkeypatch.setattr(cli.xbrl_filing, "load_zip", lambda *a: make())  # Hershey's raw zip is local data
    code = cli.main(["treasury", "inputs", "--zip", str(HSY_ZIP), "--cik", "47111", "--issuer-rows", str(bad)])
    assert code == cli.EXIT_NOT_FOUND and "are not the approved ones" in capsys.readouterr().err


@pytest.mark.skipif(not HSY_ZIP.exists(), reason="Hershey's raw zip is local data")
def test_hershey_is_unchanged_by_the_issuer_rows():
    from aegis.xbrl import filing as xf

    filing = xf.load_zip(HSY_ZIP)
    measures = tin.read_map()
    plain = tin.extract(filing, measures, cik=47111, accession="0001628280-26-008586")
    with_rows = tin.extract(filing, measures, cik=47111, accession="0001628280-26-008586",
                            issuer_rows=tin.read_issuer_rows(tin.ISSUER_ROWS, measures))  # fmt: skip
    assert plain.values == with_rows.values


def test_a_row_whose_concept_is_tagged_off_the_statement_is_not_applied(tmp_path):
    f = make(cf=["PaymentsToAcquireProductiveAssets", "NetCashProvidedByUsedInOperatingActivities"],
             facts=[fact("PaymentsToAcquireProductiveAssets", FY, 25),
                    fact("CapitalExpendituresOther", FY, 25)])  # fmt: skip
    v = run(f, rows(tmp_path, f"C5,42,{ACC},capex,us-gaap:CapitalExpendituresOther,direct,y")).get("capex")
    assert v.status == "other_measure" and "is not a line of the statement" in v.detail


# provenance and reconciliation of a summed row (found in the 5d-iii rerun)


def test_a_summed_rows_source_names_every_part(tmp_path):
    v = run(da_filing(), rows(tmp_path, SUM)).get("depreciation_and_amortization")
    assert tfu._src(v) == ("depreciation_and_amortization (Depreciation + AmortizationOfIntangibleAssets, statement, "
                           f"{FY[1]})")  # fmt: skip


def m1_db(tmp_path, facts):
    import duckdb

    db = tmp_path / "m1.duckdb"
    con = duckdb.connect(str(db))
    con.execute("create table fact (cik integer, taxonomy varchar, concept varchar, unit varchar, value decimal(38,6),"
                " period_start date, period_end date, accession varchar)")  # fmt: skip
    for tax, concept, value in facts:
        start, end = (None, END) if concept.startswith("Cash") else FY
        con.execute("insert into fact values (42, ?, ?, 'USD', ?, ?, ?, ?)", [tax, concept, value, start, end, ACC])
    con.close()
    return db


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        ([("us-gaap", "Depreciation", 40), ("us-gaap", "AmortizationOfIntangibleAssets", 60)], "match (sum of parts)"),
        ([("us-gaap", "Depreciation", 40), ("us-gaap", "AmortizationOfIntangibleAssets", 61)], "differs: M1 40"),
        ([("us-gaap", "Depreciation", 40)], "not in M1"),
        (
            [
                ("us-gaap", "Depreciation", 40),
                ("us-gaap", "Depreciation", 41),
                ("us-gaap", "AmortizationOfIntangibleAssets", 60),
            ],
            "differs",
        ),
    ],
)
def test_a_summed_row_reconciles_part_by_part(tmp_path, facts, expected):
    got = run(da_filing(), rows(tmp_path, SUM))
    checked = {v.measure: s for v, s in tin.reconcile(got, m1_db(tmp_path, facts), 42) if v.offset == 0}
    assert checked["depreciation_and_amortization"].startswith(expected)


def test_a_row_of_another_taxonomy_is_looked_up_under_its_own_prefix(tmp_path):
    f = make(bs=["Assets"])
    f.facts.append(Fact("cvx:CashExcludingTimeDeposits", Decimal(7), -3, None, END, tin.USD, (), False, None, None,
                        "0000000042", None))  # fmt: skip
    f.presentation["r/bs"].append(("us-gaap:StatementLineItems", "cvx:CashExcludingTimeDeposits"))
    got = run(f, rows(tmp_path, f"C11,42,{ACC},cash,cvx:CashExcludingTimeDeposits,direct,y"))
    assert (got.get("cash").status, got.get("cash").value) == ("issuer_row", Decimal(7))
    wrong = m1_db(tmp_path, [("us-gaap", "CashExcludingTimeDeposits", 7)])  # same name, us-gaap: not the same fact
    assert {v.measure: s for v, s in tin.reconcile(got, wrong, 42) if v.offset == 0}["cash"] == "not in M1"
