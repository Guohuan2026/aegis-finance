"""Accounting QA: known answers on synthetic statements, exact residuals, tolerance and missing inputs."""

from decimal import Decimal

import pytest
from conftest import K24, synthetic_company, write_overrides

from aegis.qa import checks
from aegis.standardize import statements as st
from aegis.store import db


def qa_for(con, tmp_path, company, basis="as_first_reported", overrides=()):
    db.load_companyfacts(con, company.write(tmp_path / "cf.json"))
    if overrides:
        db.load_overrides(con, write_overrides(tmp_path / "o.csv", list(overrides)))
    return checks.run_checks(st.standardize(con, 999, st.Basis.parse(basis)))


def result(qa, fiscal_year, name):
    return qa[(qa.fiscal_year == fiscal_year) & (qa.check_name == name)].iloc[0]


@pytest.mark.parametrize("basis", ["as_first_reported", "latest"])
def test_consistent_statements_pass_every_check(con, tmp_path, basis):
    qa = qa_for(con, tmp_path, synthetic_company(), basis)
    assert len(qa) == len(checks.CHECKS) * 2 and set(qa.status) == {"pass"}


def test_a_broken_cash_flow_is_measured_exactly(con, tmp_path):
    company = synthetic_company()
    company.remove("NetCashProvidedByUsedInOperatingActivities", K24["accn"], "2024-12-31")
    company.flows(K24, 2024, {"NetCashProvidedByUsedInOperatingActivities": 147})
    r = result(qa_for(con, tmp_path, company), 2024, "cf_statement_internal")
    assert (r.status, r.residual) == ("fail", Decimal(-3000))


def test_untagged_held_for_sale_line_breaks_until_a_cited_supplement_is_added(con, tmp_path):
    r = result(qa_for(con, tmp_path, synthetic_company(hfs_2024=-5)), 2024, "cf_statement_internal")
    assert (r.status, r.residual) == ("fail", Decimal(5000))
    assert "held_for_sale_cash_change" in r.detail


def test_cited_supplement_closes_the_held_for_sale_break(con, tmp_path):
    supplement = {"override_id": "s1", "cik": 999, "kind": "supplement", "line_item": "held_for_sale_cash_change",
                  "fiscal_year": 2024, "accession": K24["accn"], "value": -5000}  # fmt: skip
    qa = qa_for(con, tmp_path, synthetic_company(hfs_2024=-5), overrides=[supplement])
    assert set(qa.status) == {"pass"}


def test_missing_required_input_is_reported_not_assumed(con, tmp_path):
    company = synthetic_company()
    company.remove("GrossProfit", K24["accn"], "2024-12-31")
    r = result(qa_for(con, tmp_path, company), 2024, "is_gross_profit")
    assert (r.status, r.detail) == ("missing_input", "missing: gross_profit")


@pytest.mark.parametrize(
    ("values", "unit"),
    [([Decimal(11_692_576_000), Decimal(7_769_885_000)], 1000), ([Decimal(5_000_000), Decimal(0)], 10**6),
     ([Decimal("4.25"), Decimal(1)], 1)],
)  # fmt: skip
def test_display_unit_is_inferred_from_the_values(values, unit):
    assert checks.display_unit(values) == unit


def test_tolerance_is_half_a_display_unit_per_value():
    std = st.pd.DataFrame(
        [[1, "b", 2024, None, None, "IS", name, Decimal(v), "fact", None, "a", None, None]
         for name, v in [("revenue", 1_000_000), ("cogs", -600_000), ("gross_profit", 401_000)]],
        columns=st.STD_COLUMNS,
    )  # fmt: skip
    r = result(checks.run_checks(std), 2024, "is_gross_profit")
    assert (r.tolerance, r.residual, r.status) == (Decimal(1500), Decimal(-1000), "pass")  # 3 values x 500


RESTRUCTURING = {"override_id": "s2", "cik": 999, "kind": "supplement", "line_item": "restructuring_costs",
                 "fiscal_year": 2024, "accession": K24["accn"], "value": -10_000}  # fmt: skip


def test_untagged_operating_line_breaks_the_operating_footing(con, tmp_path):
    r = result(qa_for(con, tmp_path, synthetic_company(restructuring_2024=10)), 2024, "is_operating_income")
    assert (r.status, r.residual) == ("fail", Decimal(10_000))


def test_cited_operating_line_closes_the_operating_footing(con, tmp_path):
    qa = qa_for(con, tmp_path, synthetic_company(restructuring_2024=10), overrides=[RESTRUCTURING])
    assert set(qa.status) == {"pass"}
