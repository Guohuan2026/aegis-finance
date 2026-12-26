"""Per-class share counts: parsing, validation and tie-outs to the filing's XBRL totals (D-026)."""

import csv
import sys
from datetime import date
from pathlib import Path

import pytest

from aegis import shares
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json"
COUNTS = ROOT / "data/curated/share_counts.csv"
RAW = ROOT / "data/raw/sec/2026-11-25/hsy_filings"
RETIRED_2019 = 138_348_719  # treasury shares retired in 2019 (FY2020 10-K, share activity table)

sys.path.insert(0, str(ROOT / "scripts"))
import make_share_counts  # noqa: E402


@pytest.fixture(scope="module")
def con():
    con = db.connect()
    db.load_companyfacts(con, FIXTURE)
    return con


def write_counts(path: Path, rows: list[dict]) -> Path:
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=shares.COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_both_caption_wordings_parse():
    assert make_share_counts._counts("163,439,248 in 2022 and 160,939,248 in 2021") == {2022: 163_439_248,
                                                                                        2021: 160_939_248}  # fmt: skip
    assert make_share_counts._counts("166,939,511 in 2025 and 2024") == {2025: 166_939_511, 2024: 166_939_511}
    with pytest.raises(ValueError, match="unrecognized"):
        make_share_counts._counts("none in 2025 and 2024")


def test_curated_table_is_cited_and_complete():
    frame = shares.read_counts(COUNTS)
    assert len(frame) == 21 and frame.as_of.nunique() == 7  # 2019-2025, three printed counts each
    assert frame.citation.str.contains("Consolidated Balance Sheets, caption:").all()
    assert frame.approved_by.notna().all()  # approved by a person (H9, 2026-11-28); a new row needs a review
    wide = shares.outstanding_by_class(frame).set_index(["as_of", "share_class"])
    assert wide.loc[(date(2025, 12, 31), "common")].tolist() == [166_939_511, 18_713_369, 148_226_142]
    assert wide.loc[(date(2025, 12, 31), "class_b")].tolist() == [54_613_514, 0, 54_613_514]


@pytest.mark.skipif(not RAW.exists(), reason="raw 10-K snapshots are local only (data/raw is not committed)")
def test_script_reproduces_the_curated_table(tmp_path):
    documents = sorted(RAW.glob("*hsy-20??1231.htm"))
    assert len(documents) == 6
    make_share_counts.main(documents, tmp_path / "counts.csv")
    assert (tmp_path / "counts.csv").read_text() == COUNTS.read_text()


@pytest.mark.skipif(not RAW.exists(), reason="raw 10-K snapshots are local only (data/raw is not committed)")
def test_a_regenerated_row_keeps_its_approval_only_if_unchanged(tmp_path):
    with open(COUNTS, newline="") as fh:
        old = list(csv.DictReader(fh))
    old[0]["shares"] = str(int(old[0]["shares"]) + 1)  # this approved row no longer matches the filing
    edited = tmp_path / "edited.csv"
    with open(edited, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=make_share_counts.COLUMNS)
        writer.writeheader()
        writer.writerows(old)
    out = tmp_path / "counts.csv"
    make_share_counts.main(sorted(RAW.glob("*hsy-20??1231.htm")), out, keep_approvals_from=edited)
    with open(out, newline="") as fh:
        new = list(csv.DictReader(fh))
    assert new[0]["approved_by"] == ""
    assert {r["approved_by"] for r in new[1:]} == {old[1]["approved_by"]} != {""}


def test_counts_tie_to_xbrl_except_the_stale_2019_issued_fact(con):
    result = shares.tieouts(con, shares.read_counts(COUNTS))
    assert len(result) == 21
    failed = result[result.status != "pass"]
    assert len(failed) == 1, result.to_string()
    row = failed.iloc[0]
    # The FY2020 10-K tags 2019-12-31 issued shares at the pre-retirement count (as at 2018-12-31), while
    # its printed balance sheet, share table and equity statement show the count after the 2019
    # retirement. Treasury and outstanding facts for the same date agree with the printed counts.
    assert (row.as_of, row.check_name, row.status, row.residual) == (date(2019, 12, 31), "issued_total", "fail",
                                                                     -RETIRED_2019)  # fmt: skip
    assert row.expected == 359_901_744


def test_a_changed_count_fails_and_a_missing_fact_is_reported(con, tmp_path):
    frame = shares.read_counts(COUNTS)
    latest = frame[frame.as_of == date(2025, 12, 31)].copy()
    latest.loc[latest.kind == "treasury", "shares"] += 1
    result = shares.tieouts(con, latest).set_index("check_name")
    assert result.status.to_dict() == {"issued_total": "pass", "treasury": "fail", "outstanding": "fail"}
    assert result.residual.tolist() == [0, 1, -1]
    latest["accession"] = "0000000000-00-000000"
    assert (shares.tieouts(con, latest).status == "missing_input").all()


@pytest.mark.parametrize(
    ("change", "message"),
    [({"share_class": "class_c"}, "unknown share_class"), ({"citation": " "}, "citation and author"),
     ({"shares": "1,000"}, "whole, non-negative")],
)  # fmt: skip
def test_invalid_rows_are_rejected(tmp_path, change, message):
    row = {"cik": 47111, "as_of": "2025-12-31", "accession": "a", "share_class": "common", "kind": "issued",
           "shares": "1000", "citation": "10-K caption", "author": "test", "approved_by": ""}  # fmt: skip
    with pytest.raises(ValueError, match=message):
        shares.read_counts(write_counts(tmp_path / "c.csv", [{**row, **change}]))
    with pytest.raises(ValueError, match="duplicate"):
        shares.read_counts(write_counts(tmp_path / "d.csv", [row, row]))
