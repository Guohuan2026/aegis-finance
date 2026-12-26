"""Store: idempotent loading, vintages, duplicates and conflicts, exact values, provenance checks."""

import hashlib
import json
from datetime import datetime
from decimal import Decimal

import pytest
from conftest import K23, K24, CompanyFacts, synthetic_company, write_overrides, write_submissions

from aegis.store import db

FILING = {"accn": "0000000999-25-000001", "fy": 2024, "filed": "2025-02-20"}


def small_company() -> CompanyFacts:
    cf = CompanyFacts()
    cf.add("Assets", 1_000_000, "2024-12-31", **FILING)
    cf.add("Assets", 900_000, "2023-12-31", **FILING)
    cf.add("Revenues", 500_000, "2024-12-31", start="2024-01-01", **FILING)
    cf.add("EarningsPerShareBasic", 4.25, "2024-12-31", start="2024-01-01", unit="USD/shares", **FILING)
    return cf


def test_load_counts_rows_and_reload_is_a_no_op(con, tmp_path):
    path = small_company().write(tmp_path / "cf.json")
    first = db.load_companyfacts(con, path)
    assert (first.facts_inserted, first.conflicts, first.duplicates_identical) == (4, 0, 0)
    sums = db.table_checksums(con)
    again = db.load_companyfacts(con, path)
    assert again.snapshot_id == first.snapshot_id and again.facts_inserted == 0
    assert db.table_checksums(con) == sums
    assert con.execute("SELECT count(*) FROM source_snapshot").fetchone()[0] == 1


def test_rebuild_from_the_same_bytes_gives_identical_tables(tmp_path):
    path = small_company().write(tmp_path / "cf.json")
    sums = []
    for _ in range(2):
        con = db.connect()
        db.load_companyfacts(con, path)
        sums.append(db.table_checksums(con))
    assert sums[0] == sums[1]


def test_every_vintage_is_kept(con, tmp_path):
    cf = small_company()
    cf.add("Assets", 905_000, "2023-12-31", accn="0000000999-24-000001", fy=2023, filed="2024-02-20")
    db.load_companyfacts(con, cf.write(tmp_path / "cf.json"))
    rows = con.execute("SELECT accession, value FROM fact WHERE concept = 'Assets' AND period_end = '2023-12-31'")
    assert sorted(rows.fetchall()) == [("0000000999-24-000001", 905_000), ("0000000999-25-000001", 900_000)]


def test_identical_duplicate_collapses_to_one_row(con, tmp_path):
    cf = small_company().add("Assets", 1_000_000, "2024-12-31", **FILING)
    report = db.load_companyfacts(con, cf.write(tmp_path / "cf.json"))
    assert (report.facts_inserted, report.duplicates_identical, report.conflicts) == (4, 1, 0)


def test_conflicting_duplicate_is_excluded_and_recorded(con, tmp_path):
    cf = small_company().add("Assets", 1_000_001, "2024-12-31", **FILING)
    report = db.load_companyfacts(con, cf.write(tmp_path / "cf.json"))
    assert report.conflicts == 1 and report.facts_inserted == 3
    assert (
        con.execute("SELECT count(*) FROM fact WHERE concept = 'Assets' AND period_end = '2024-12-31'").fetchone()[0]
        == 0
    )
    kind, concept, detail = con.execute("SELECT kind, concept, detail FROM data_exception").fetchone()
    assert (kind, concept) == ("conflicting_duplicate", "Assets") and "1000001" in detail


def test_changed_value_in_a_later_snapshot_is_recorded_not_overwritten(con, tmp_path):
    db.load_companyfacts(con, small_company().write(tmp_path / "a.json"))
    later = small_company()
    later.facts["us-gaap"]["Revenues"]["units"]["USD"][0]["val"] = 510_000
    report = db.load_companyfacts(con, later.write(tmp_path / "b.json"))
    assert report.value_changes == 1 and report.facts_inserted == 0
    assert con.execute("SELECT value FROM fact WHERE concept = 'Revenues'").fetchone()[0] == 500_000
    assert con.execute("SELECT kind FROM data_exception").fetchone()[0] == "snapshot_value_change"


def test_values_are_exact_decimals(con, tmp_path):
    db.load_companyfacts(con, small_company().write(tmp_path / "cf.json"))
    eps = con.execute("SELECT value FROM fact WHERE concept = 'EarningsPerShareBasic'").fetchone()[0]
    assert eps == Decimal("4.25")


def test_values_finer_than_the_stored_scale_are_refused(con, tmp_path):
    cf = small_company().add("Ratio", 0.1234567, "2024-12-31", unit="pure", **FILING)
    with pytest.raises(ValueError, match="decimals"):
        db.load_companyfacts(con, cf.write(tmp_path / "cf.json"))
    assert con.execute("SELECT count(*) FROM source_snapshot").fetchone()[0] == 0


def test_manifest_hash_is_rechecked(tmp_path):
    path = small_company().write(tmp_path / "cf.json")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {"retrieved": "2026-11-25T04:54:40-0500", "files": {"cf.json": {"sha256": digest, "url": "u"}}}
    (tmp_path / "MANIFEST.json").write_text(json.dumps(manifest))
    assert db.manifest_entry(path) == {"url": "u", "retrieved_at": "2026-11-25T04:54:40-0500"}
    path.write_text(path.read_text().replace("1000000", "1000001"))
    with pytest.raises(db.SnapshotIntegrityError):
        db.manifest_entry(path)


@pytest.mark.parametrize(
    ("field", "value", "message"), [("citation", " ", "citation"), ("kind", "plug", "unknown kind")]
)
def test_overrides_need_a_citation_and_a_known_kind(con, tmp_path, field, value, message):
    row = {"override_id": "o1", "cik": 999, "kind": "supplement", "line_item": "cash", "fiscal_year": 2024,
           "accession": FILING["accn"], "value": 5} | {field: value}  # fmt: skip
    with pytest.raises(ValueError, match=message):
        db.load_overrides(con, write_overrides(tmp_path / "o.csv", [row]))


def test_submissions_give_acceptance_times_and_reload_is_a_no_op(con, tmp_path):
    db.load_companyfacts(con, synthetic_company().write(tmp_path / "cf.json"))
    filings = [(K24["accn"], "10-K", K24["filed"], "2025-02-20T22:00:00.000Z"),
               (K23["accn"], "10-K", "2024-02-21", "2024-02-20T15:00:00.000Z")]  # fmt: skip
    path = write_submissions(tmp_path / "s.json", filings)
    assert db.load_submissions(con, path) == 2
    assert db.load_submissions(con, path) == 0
    stored = dict(con.execute("SELECT accession, accepted_at FROM filing_acceptance").fetchall())
    assert stored[K24["accn"]] == datetime(2025, 2, 20, 22, 0)  # UTC, as the feed gives it
    # the two SEC feeds disagree on K23's filing date: recorded, not resolved
    [(kind, accession)] = con.execute("SELECT kind, accession FROM data_exception").fetchall()
    assert (kind, accession) == ("filing_date_mismatch", K23["accn"])
