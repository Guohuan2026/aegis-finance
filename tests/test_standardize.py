"""Standardization: filing basis, per-filing tag resolution, coherence, signs, derived lines, overrides."""

from decimal import Decimal

import pytest
from conftest import K23, K24, synthetic_company, write_overrides, write_submissions

from aegis.standardize import statements as st
from aegis.store import db

SUPPLEMENT_ONLY = {"held_for_sale_cash_change", "restructuring_costs", "impairment_charges"}


def build(con, tmp_path, basis="as_first_reported", overrides=(), company=None):
    db.load_companyfacts(con, (company or synthetic_company()).write(tmp_path / "cf.json"))
    if overrides:
        db.load_overrides(con, write_overrides(tmp_path / "o.csv", list(overrides)))
    return st.standardize(con, 999, st.Basis.parse(basis))


def value(std, fiscal_year, line_item):
    row = std[(std.fiscal_year == fiscal_year) & (std.line_item == line_item)]
    assert len(row) == 1, f"{line_item} {fiscal_year}: {len(row)} rows"
    return row.iloc[0]


def test_configuration_is_consistent():
    items, cmap = st.load_line_items(), st.load_concept_map()
    assert set(cmap) <= set(items), "concept map names unknown line items"
    for item in items.values():
        assert item.statement in st.STATEMENTS and item.period in ("duration", "instant", "opening")
        if item.formula:
            assert item.name not in cmap and all(name in items for _, name in item.formula)
        else:
            assert item.name in cmap or item.name in SUPPLEMENT_ONLY, f"{item.name} has no source"
    assert all(sign in (1, -1) for pairs in cmap.values() for _, sign in pairs)


def test_first_reported_and_latest_differ_only_where_the_filer_recast(con, tmp_path):
    first = build(con, tmp_path)
    latest = st.standardize(con, 999, st.Basis.parse("latest"))
    assert value(first, 2023, "revenue").value == 900_000 and value(first, 2023, "revenue").accession == K23["accn"]
    assert value(latest, 2023, "revenue").value == 905_000 and value(latest, 2023, "revenue").accession == K24["accn"]
    assert value(first, 2023, "gross_profit").value == value(latest, 2023, "gross_profit").value == 350_000


def test_tags_are_resolved_per_filing(con, tmp_path):
    first = build(con, tmp_path)
    assert value(first, 2023, "long_term_debt").concept == "LongTermDebtNoncurrent"
    assert value(first, 2024, "long_term_debt").concept == "LongTermDebtAndCapitalLeaseObligations"


@pytest.mark.parametrize("basis", ["as_first_reported", "latest"])
def test_each_statement_period_comes_from_one_filing(con, tmp_path, basis):
    std = build(con, tmp_path, basis)
    assert std.groupby(["fiscal_year", "statement"]).accession.nunique().max() == 1


def test_as_of_cutoff_ignores_later_filings(con, tmp_path):
    std = build(con, tmp_path, "as_of:2024-12-31")
    assert set(std.fiscal_year) == {2023}
    assert value(std, 2023, "revenue").value == 900_000


@pytest.mark.parametrize(
    ("accepted", "as_of", "uses_k24"),
    [
        ("2025-02-20T22:00:00.000Z", "2025-02-20", False),  # 17:00 EST: after that day's close
        ("2025-02-20T22:00:00.000Z", "2025-02-21", True),
        ("2025-02-20T15:00:00.000Z", "2025-02-20", True),  # 10:00 EST
        (None, "2025-02-20", False),  # no acceptance time: usable from the first close after the filing date
        (None, "2025-02-21", True),
    ],
)
def test_as_of_cutoff_is_the_market_close(con, tmp_path, accepted, as_of, uses_k24):
    if accepted:
        db.load_submissions(
            con, write_submissions(tmp_path / "s.json", [(K24["accn"], "10-K", K24["filed"], accepted)])
        )
    std = build(con, tmp_path, f"as_of:{as_of}")
    assert (K24["accn"] in set(std.accession)) == uses_k24
    assert (2024 in set(std.fiscal_year)) == uses_k24


def test_signs_follow_the_convention(con, tmp_path):
    std = build(con, tmp_path)
    assert value(std, 2024, "cogs").value == -600_000  # expense reduces income
    assert value(std, 2024, "income_tax").value == -25_000
    assert value(std, 2024, "capex").value == -80_000  # outflow reduces cash
    assert value(std, 2024, "total_assets").value == 1_000_000


def test_derived_lines(con, tmp_path):
    std = build(con, tmp_path, company=synthetic_company(restructuring_2024=10))
    other = value(std, 2024, "other_operating")
    assert (other.value, other.source) == (-10_000, "derived")  # 140 - 400 + 250
    assert value(std, 2024, "total_debt").value == 20_000 + 30_000 + 400_000


def test_opening_cash_comes_from_the_same_filing(con, tmp_path):
    std = build(con, tmp_path)
    opening = value(std, 2024, "cash_cf_begin")
    assert (opening.value, opening.accession, str(opening.period_end)) == (100_000, K24["accn"], "2023-12-31")


HFS = {"override_id": "s1", "cik": 999, "kind": "supplement", "line_item": "held_for_sale_cash_change",
       "fiscal_year": 2024, "accession": K24["accn"], "value": -5000}  # fmt: skip


def test_supplement_applies_only_to_the_filing_it_cites(con, tmp_path):
    std = build(con, tmp_path, overrides=[HFS | {"fiscal_year": 2023, "accession": K23["accn"]}])
    assert value(std, 2023, "held_for_sale_cash_change").source == "override"
    latest = st.standardize(con, 999, st.Basis.parse("latest"))
    assert latest[(latest.line_item == "held_for_sale_cash_change")].empty  # FY2023 now comes from K24


def test_supplement_cannot_replace_a_reported_value(con, tmp_path):
    with pytest.raises(ValueError, match="filing reports it"):
        build(con, tmp_path, overrides=[HFS | {"line_item": "cfo"}])


def test_correction_replaces_a_reported_value_and_is_traceable(con, tmp_path):
    std = build(con, tmp_path, overrides=[HFS | {"kind": "correction", "line_item": "cfo", "value": 151_000}])
    row = value(std, 2024, "cfo")
    assert (row.value, row.source, row.override_id) == (Decimal(151_000), "override", "s1")


def test_saved_rows_round_trip(con, tmp_path):
    std = build(con, tmp_path)
    db.replace_company_rows(con, "std_financials", std, 999, "as_first_reported")
    db.replace_company_rows(con, "std_financials", std, 999, "as_first_reported")  # replace, not append
    assert con.execute("SELECT count(*) FROM std_financials").fetchone()[0] == len(std)
    saved = con.execute("SELECT value FROM std_financials WHERE fiscal_year = 2024 AND line_item = 'cogs'")
    assert saved.fetchone()[0] == -600_000
