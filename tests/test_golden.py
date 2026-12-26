"""Golden files from the printed Hershey 10-Ks (D-021): internal footing, the locked G1 scope, and
agreement with the standardized statements on both bases, FY2021-FY2025.

The golden files are read from the human-readable statements (scripts/make_golden.py, keyed by printed
captions), never from the XBRL feed. The scope file freezes, for each basis, fiscal year and statement,
the filing the statement must come from.
"""

import csv
from decimal import Decimal
from itertools import product
from pathlib import Path

import pandas as pd
import pytest

from aegis.qa import checks
from aegis.standardize import statements as st
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests/golden"
FIXTURE = ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json"
OVERRIDES = ROOT / "data/curated/overrides.csv"
HSY = 47111
FILES = {
    "0000047111-22-000017": "hsy_fy2021_10k.csv",
    "0000047111-23-000012": "hsy_fy2022_10k.csv",
    "0000047111-24-000009": "hsy_fy2023_10k.csv",
    "0000047111-25-000014": "hsy_fy2024_10k.csv",
    "0001628280-26-008586": "hsy_fy2025_10k.csv",
}
BASES, YEARS, STATEMENTS = ("as_first_reported", "latest"), range(2021, 2026), ("IS", "BS", "CF")
HALF_THOUSAND = Decimal(500)  # the 10-Ks print thousands
COMPARED = {"as_first_reported": 265, "latest": 262}  # printed values compared (dashes for absent lines excluded)


def read(path: Path) -> list[dict]:
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def golden(accession: str) -> dict[tuple[str, int, str], Decimal]:
    return {(r["statement"], int(r["fiscal_year"]), r["line_item"]): Decimal(r["value_thousands"]) * 1000
            for r in read(GOLDEN / FILES[accession])}  # fmt: skip


def golden_frame(accession: str) -> pd.DataFrame:
    rows = [[HSY, "golden", fy, None, None, code, item, value, "golden", None, accession, None, None]
            for (code, fy, item), value in golden(accession).items()]  # fmt: skip
    return pd.DataFrame(rows, columns=st.STD_COLUMNS)


@pytest.mark.parametrize("accession", FILES)
def test_golden_file_foots_internally(accession):
    qa = checks.run_checks(golden_frame(accession))
    assert len(qa) > 0 and set(qa.status) == {"pass"}, qa[qa.status != "pass"].to_string()


def test_scope_is_locked_for_both_bases_and_fy2021_to_fy2025():
    scope = read(GOLDEN / "locked_scope.csv")
    assert sorted((r["basis"], int(r["fiscal_year"]), r["statement"]) for r in scope) == sorted(
        product(BASES, YEARS, STATEMENTS)
    )
    assert {r["accession"] for r in scope} <= FILES.keys()


@pytest.fixture(scope="module")
def standardized():
    con = db.connect()
    db.load_companyfacts(con, FIXTURE)
    db.load_overrides(con, OVERRIDES)
    return {basis: st.standardize(con, HSY, st.Basis.parse(basis)) for basis in BASES}


@pytest.mark.parametrize("basis", BASES)
def test_standardized_statements_match_the_printed_10ks(standardized, basis):
    """Every standardized value in scope equals the printed value (within half a printed unit) and
    comes from the locked filing. A printed dash is zero: an absent optional line agrees with it."""
    std = standardized[basis]
    problems, compared = [], 0
    for r in (r for r in read(GOLDEN / "locked_scope.csv") if r["basis"] == basis):
        fy, code, accession = int(r["fiscal_year"]), r["statement"], r["accession"]
        part = std[(std.fiscal_year == fy) & (std.statement == code)]
        if set(part.accession) != {accession}:
            problems.append((fy, code, "source", sorted(set(part.accession))))
        values = part[part.source != "derived"].set_index("line_item").value
        printed = {item: v for (c, y, item), v in golden(accession).items() if (c, y) == (code, fy)}
        for item, expected in printed.items():
            got = values.get(item)
            if got is None and expected == 0:
                continue
            if got is None or abs(got - expected) > HALF_THOUSAND:
                problems.append((fy, code, item, expected, got))
            compared += 1
        unchecked = set(values.index) - printed.keys()
        if unchecked:
            problems.append((fy, code, "not in the printed statement", sorted(unchecked)))
    assert not problems, problems
    assert compared == COMPARED[basis]  # values checked; a drop means lost coverage
