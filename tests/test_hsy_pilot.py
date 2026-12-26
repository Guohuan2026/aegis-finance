"""Hershey pilot on the committed public-data fixture: accounting checks (G1) and the FY2025 golden file."""

import csv
from decimal import Decimal
from pathlib import Path

import pytest

from aegis.qa import checks
from aegis.standardize import statements as st
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json"
OVERRIDES = ROOT / "data/curated/overrides.csv"
GOLDEN = ROOT / "tests/golden/hsy_fy2025_10k.csv"
HSY = 47111
YEARS = list(range(2019, 2026))
FY2025_10K = "0001628280-26-008586"  # filed 2026-02-17, accepted 16:20:15 ET (after the close)
SUBMISSIONS = ROOT / "tests/fixtures/hsy_submissions_trimmed.json"
HALF_THOUSAND = 500  # the 10-K prints thousands


def pilot(basis: str, overrides: bool = True, submissions: bool = False):
    con = db.connect()
    db.load_companyfacts(con, FIXTURE)
    if submissions:
        db.load_submissions(con, SUBMISSIONS)
    if overrides:
        db.load_overrides(con, OVERRIDES)
    std = st.standardize(con, HSY, st.Basis.parse(basis))
    return std[std.fiscal_year.isin(YEARS)].reset_index(drop=True)


@pytest.fixture(scope="module")
def first_reported():
    return pilot("as_first_reported")


def test_every_accounting_check_passes_fy2019_to_fy2025(first_reported):
    qa = checks.run_checks(first_reported)
    assert len(qa) == len(checks.CHECKS) * len(YEARS)
    failures = qa[qa.status != "pass"]
    assert failures.empty, failures.to_string()


def test_without_supplements_exactly_the_untagged_lines_fail():
    qa = checks.run_checks(pilot("as_first_reported", overrides=False))
    failures = qa[qa.status != "pass"].set_index(["fiscal_year", "check_name"])["residual"].to_dict()
    # residual = sum of the printed lines that carry company extension tags (thousands x 1000)
    operating = {2019: 112_485 + 8_112, 2020: 9_143 + 18_503, 2021: 3_525, 2022: 1_989, 2023: 441, 2024: 29_035,
                 2025: 20_594}  # fmt: skip
    expected = {(y, "is_operating_income"): Decimal(k * 1000) for y, k in operating.items()}
    expected |= {
        (2020, "cf_statement_internal"): Decimal(11_434_000),
        (2021, "cf_statement_internal"): Decimal(-11_434_000),
    }
    assert failures == expected


def test_required_line_items_are_present_every_year(first_reported):
    required = [name for name, item in st.load_line_items().items() if item.required]
    missing = checks.coverage(first_reported, required)
    assert missing["missing"].map(len).sum() == 0, missing.to_string()


def test_each_statement_period_comes_from_its_own_10k(first_reported):
    sources = first_reported.groupby("fiscal_year")["accession"].unique().map(list).to_dict()
    assert all(len(accessions) == 1 for accessions in sources.values())
    assert sources[2025] == [FY2025_10K]


def golden() -> list[dict]:
    with open(GOLDEN, newline="") as fh:
        return list(csv.DictReader(fh))


def golden_frame():
    rows = [
        [HSY, "golden", int(r["fiscal_year"]), None, None, r["statement"], r["line_item"],
         Decimal(r["value_thousands"]) * 1000, "golden", None, FY2025_10K, None, None]
        for r in golden()
    ]  # fmt: skip
    return st.pd.DataFrame(rows, columns=st.STD_COLUMNS)


def test_golden_file_foots_internally():
    frame = golden_frame()
    qa = checks.run_checks(frame)
    assert set(qa.status) == {"pass"}, qa[qa.status != "pass"].to_string()
    assert "is_operating_income" in set(qa.check_name)


def test_standardized_statements_match_the_fy2025_10k():
    std = pilot("as_of:2026-02-18")
    got = {(r.line_item, r.fiscal_year): r for r in std.itertuples()}
    mismatches = []
    for r in golden():
        key, expected = (r["line_item"], int(r["fiscal_year"])), Decimal(r["value_thousands"]) * 1000
        row = got.get(key)
        if row is None or abs(row.value - expected) > HALF_THOUSAND or row.accession != FY2025_10K:
            mismatches.append((key, expected, None if row is None else (row.value, row.accession)))
    assert not mismatches, mismatches


@pytest.mark.parametrize("basis", ["as_first_reported", "latest"])
def test_derived_operating_residual_equals_the_cited_printed_lines(basis):
    std = pilot(basis)
    wide = std.pivot(index="fiscal_year", columns="line_item", values="value")
    cited = wide[["restructuring_costs", "impairment_charges"]].fillna(0).sum(axis=1)
    assert (wide["other_operating"] == cited).all(), (wide["other_operating"] - cited).to_dict()


def test_latest_basis_passes_every_check_with_filing_specific_supplements():
    qa = checks.run_checks(pilot("latest"))
    assert len(qa) == len(checks.CHECKS) * len(YEARS) and set(qa.status) == {"pass"}


@pytest.mark.parametrize("submissions", [True, False])
def test_fy2025_10k_is_first_usable_at_the_next_close(submissions):
    """Accepted 2026-02-17 16:20:15 ET, after that day's close (D-022). Without the acceptance time the
    filing date alone gives the same answer: usable from the first close after the filing date."""
    before = pilot("as_of:2026-02-17", submissions=submissions)
    assert before.fiscal_year.max() == 2024
    assert set(before[before.fiscal_year == 2024].accession) == {"0000047111-25-000014"}
    after = pilot("as_of:2026-02-18", submissions=submissions)
    assert set(after[after.fiscal_year == 2025].accession) == {FY2025_10K}
