"""Lineage: dependency records, explain() traces and the reviewer sample (G1 criterion 7)."""

from decimal import Decimal
from pathlib import Path

import pytest
from conftest import K24, synthetic_company, write_overrides

from aegis import cli, lineage
from aegis.standardize import statements as st
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json"
OVERRIDES = ROOT / "data/curated/overrides.csv"
SUBMISSIONS = ROOT / "tests/fixtures/hsy_submissions_trimmed.json"
HSY = 47111
CITE = "K24 statement of cash flows, p. 50"
HFS = {"override_id": "s1", "cik": 999, "kind": "supplement", "line_item": "held_for_sale_cash_change",
       "fiscal_year": 2024, "accession": K24["accn"], "value": -5000, "citation": CITE}  # fmt: skip
CORRECTION = HFS | {"override_id": "c1", "kind": "correction", "line_item": "cfo", "value": 151_000}


def saved(con, tmp_path, overrides=(), basis="as_first_reported"):
    """Load, standardize, and save values and their dependency records, as `aegis build` does."""
    db.load_companyfacts(con, synthetic_company().write(tmp_path / "cf.json"))
    if overrides:
        db.load_overrides(con, write_overrides(tmp_path / "o.csv", list(overrides)))
    std = st.standardize(con, 999, st.Basis.parse(basis))
    label = st.Basis.parse(basis).label
    db.replace_company_rows(con, "std_financials", std, 999, label)
    db.replace_company_rows(con, "output_dependency", lineage.dependencies(std), 999, label)
    return std


def test_every_value_has_its_dependency_records(con, tmp_path):
    std = saved(con, tmp_path, overrides=[HFS])
    deps = lineage.dependencies(std)
    items = st.load_line_items()
    per_output = deps.groupby("output_ref").size()
    for r in std.itertuples():
        expected = len(items[r.line_item].formula) if r.source == "derived" else 1
        assert per_output[lineage.std_ref(r.cik, r.basis, r.fiscal_year, r.line_item)] == expected
    assert len(per_output) == len(std)
    assert set(deps.operand_kind) == {"fact", "override", "std_financials"}
    assert set(deps.definition_version) == {lineage.definition_version()}


def test_reported_value_traces_to_fact_filing_and_snapshot(con, tmp_path):
    saved(con, tmp_path)
    node = lineage.explain(con, 999, "as_first_reported", 2024, "cogs")
    [fact] = node["operands"]
    assert (fact["kind"], fact["concept"], fact["accession"]) == ("fact", "CostOfGoodsAndServicesSold", K24["accn"])
    assert fact["sign"] * fact["value"] == node["value"] == Decimal(-600_000)
    assert fact["filing"]["url"] == "https://www.sec.gov/Archives/edgar/data/999/000000099925000001/"
    assert fact["snapshot_id"] == con.execute("SELECT snapshot_id FROM source_snapshot").fetchone()[0]


def test_every_reported_value_is_sign_times_its_fact(con, tmp_path):
    std = saved(con, tmp_path)
    for r in std[std.source == "fact"].itertuples():
        [fact] = lineage.explain(con, 999, r.basis, r.fiscal_year, r.line_item)["operands"]
        assert fact["sign"] * fact["value"] == r.value, r.line_item


def test_every_derived_value_is_the_signed_sum_of_its_terms(con, tmp_path):
    std = saved(con, tmp_path)
    items = st.load_line_items()
    derived = std[std.source == "derived"]
    assert set(derived.line_item) == {"total_debt", "other_operating"}
    for r in derived.itertuples():
        node = lineage.explain(con, 999, r.basis, r.fiscal_year, r.line_item)
        assert {op["line_item"] for op in node["operands"]} == {term for _, term in items[r.line_item].formula}
        assert sum(op["sign"] * op["value"] for op in node["operands"]) == node["value"] == r.value


def test_supplement_shows_its_citation_and_pending_approval(con, tmp_path):
    saved(con, tmp_path, overrides=[HFS])
    node = lineage.explain(con, 999, "as_first_reported", 2024, "held_for_sale_cash_change")
    [op] = node["operands"]
    assert (op["kind"], op["override_id"], op["approved_by"]) == ("override", "s1", None)
    text = lineage.format_explanation(node)
    assert f"citation: {CITE}" in text
    assert "approval: NOT YET APPROVED" in text
    assert "replaces reported" not in text


def test_correction_shows_the_fact_it_replaces(con, tmp_path):
    saved(con, tmp_path, overrides=[CORRECTION])
    node = lineage.explain(con, 999, "as_first_reported", 2024, "cfo")
    assert node["value"] == Decimal(151_000)
    assert node["replaced_fact"]["value"] == Decimal(150_000)
    text = lineage.format_explanation(node)
    assert "replaces reported NetCashProvidedByUsedInOperatingActivities = 150,000" in text


def test_explain_refuses_values_without_dependency_records(con, tmp_path):
    db.load_companyfacts(con, synthetic_company().write(tmp_path / "cf.json"))
    std = st.standardize(con, 999, st.Basis.parse("latest"))
    db.replace_company_rows(con, "std_financials", std, 999, "latest")
    with pytest.raises(LookupError, match="no dependency records"):
        lineage.explain(con, 999, "latest", 2024, "cogs")
    with pytest.raises(KeyError, match="no standardized value"):
        lineage.explain(con, 999, "latest", 2031, "cogs")


def test_sample_is_seeded_and_stratified(con, tmp_path):
    saved(con, tmp_path, overrides=[HFS])
    first = lineage.stratified_sample(con, 999, "as_first_reported", 3, seed=7)
    assert first == lineage.stratified_sample(con, 999, "as_first_reported", 3, seed=7)
    strata = [source for source, _, _ in first]
    assert (strata.count("fact"), strata.count("override"), strata.count("derived")) == (3, 1, 3)
    report = lineage.sample_report(con, 999, "as_first_reported", 3, seed=7)
    assert report.count("- [ ] traced by reviewer") == 7


@pytest.fixture(scope="module")
def hsy_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("hsy") / "hsy.duckdb"
    args = ["build", "--companyfacts", str(FIXTURE), "--submissions", str(SUBMISSIONS), "--overrides", str(OVERRIDES),
            "--db", str(path), "--from-year", "2019"]  # fmt: skip
    assert cli.main(args) == 0
    return path


def test_hsy_total_debt_traces_to_the_fy2025_10k(hsy_db):
    con = db.connect(hsy_db)
    node = lineage.explain(con, HSY, "latest", 2025, "total_debt")
    assert {op["line_item"] for op in node["operands"]} == {"short_term_debt", "current_ltd", "long_term_debt"}
    leaves = [leaf for op in node["operands"] for leaf in op["operands"]]
    assert {leaf["accession"] for leaf in leaves} == {"0001628280-26-008586"}
    assert sum(op["sign"] * op["value"] for op in node["operands"]) == node["value"]


def test_hsy_supplement_traces_to_the_printed_statement(hsy_db):
    con = db.connect(hsy_db)
    node = lineage.explain(con, HSY, "as_first_reported", 2020, "restructuring_costs")
    [op] = node["operands"]
    assert (op["override_id"], op["value"]) == ("hsy-rc-fy2020-k2020", Decimal(-18_503_000))
    assert "hsy-20201231.htm" in op["citation"]
    assert node["filing"]["accession"] == "0000047111-21-000007"
    assert node["filing"]["availability"] == "filing_date_fallback"  # FY2020 10-K: not in the recent feed


def test_cli_explain_and_sample(hsy_db, tmp_path, capsys):
    base = ["--db", str(hsy_db), "--cik", str(HSY), "--basis", "latest"]
    assert cli.main(["explain", *base, "--year", "2025", "--line-item", "total_debt"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("total_debt FY2025 [latest] = ")
    assert "https://www.sec.gov/Archives/edgar/data/47111/000162828026008586/" in out
    assert "filed 2026-02-17, accepted 2026-02-17 21:20:15 UTC, usable from the 2026-02-18 close" in out
    assert cli.main(["explain", *base, "--year", "2025", "--line-item", "no_such_line"]) == cli.EXIT_NOT_FOUND
    out_file = tmp_path / "sample.md"
    assert cli.main(["sample", *base, "--per-stratum", "4", "--out", str(out_file)]) == 0
    report = out_file.read_text()
    assert report.count("- [ ] traced by reviewer") == 12
    assert "approval: Guohuan 2026-11-28" in report and "NOT YET APPROVED" not in report  # H9
