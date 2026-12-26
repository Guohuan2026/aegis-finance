"""The cited repurchase table (K4, L5; D-042): reading and validation."""

import csv
from datetime import date
from pathlib import Path

import pytest

from aegis import buybacks

TABLE = Path(__file__).resolve().parents[1] / "data/curated/buyback_authorizations.csv"


def test_the_hsy_table_reads_with_every_row_cited():
    frame = buybacks.read_authorizations(TABLE)
    assert len(frame) == 17 and set(frame.kind) == set(buybacks.KINDS)
    assert (frame.cik == 47111).all() and frame.event_id.is_unique
    assert (frame.author == "claude").all()
    assert (frame.approved_by != "").all()  # approved by a person (H9, 2026-11-30); a new row needs a review
    fy = frame[(frame.period_start == date(2024, 1, 1)) & (frame.period_end == date(2024, 12, 31))]
    assert fy.set_index("kind").amount.to_dict() == {"program_purchases": 400_000_000, "offset_purchases": 94_200_000}
    june = frame[frame.kind == "authorized"].iloc[0]
    assert (june.program, june.amount, june.date_precision) == ("2026-06", 500_000_000, "month")


def _authorized(rows):
    return next(r for r in rows if r["kind"] == "authorized")


def _write(tmp_path, change):
    with open(TABLE, newline="") as fh:
        rows = list(csv.DictReader(fh))
    change(rows)
    path = tmp_path / "bb.csv"
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=buybacks.COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return path


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda rows: rows[0].update(kind="dividends"), "unknown kind"),
        (lambda rows: rows[0].update(quotes=" "), "citation and the quoted text"),
        (lambda rows: rows[1].update(event_id=rows[0]["event_id"]), "duplicate event_id"),
        (lambda rows: rows[0].update(period_start=""), "needs period_start"),
        (lambda rows: rows[6].update(program=""), "names its program"),
        (lambda rows: rows[6].update(program="December 2023"), "names its program"),
        (lambda rows: _authorized(rows).update(program="2026-07"), "its approval month, 2026-06"),
        (lambda rows: _authorized(rows).update(period_end="2026-06-01"), "the month's last day"),
        (lambda rows: rows[0].update(amount="-1"), "amount must be >= 0"),
        (lambda rows: rows[0].update(date_precision="year"), "date_precision"),
    ],
)
def test_a_malformed_row_is_refused(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        buybacks.read_authorizations(_write(tmp_path, change))
