"""The analyst's dated price input (M3 increment 7, slice 7a; D-099). Synthetic prices only (TT5 A)."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import pytest

from aegis import cli
from aegis.valuation import price as vp

ROOT = Path(__file__).resolve().parents[1]
ROW = {"cik": "47111", "price_date": "2026-11-25", "close": "150.00", "currency": "USD", "shares_basis": "common",
       "source_name": "Synthetic test source", "source_url_or_ref": "test ref", "recorded_by": "tester",
       "recorded_at": "2026-11-25T18:00:00-05:00"}  # fmt: skip


def write(path: Path, rows: list[dict], fields=vp.FIELDS) -> Path:
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    return path


def rows(*changes: dict) -> list[dict]:
    return [{**ROW, **c} for c in changes]


def test_the_latest_close_on_or_before_the_cutoff_is_used(tmp_path):
    early = {"price_date": "2026-11-20", "close": "140", "recorded_at": "2026-11-21T09:00"}
    later = {"price_date": "2026-12-01", "recorded_at": "2026-12-01T17:00:00-05:00"}
    other = {"cik": "1", "price_date": "2026-11-27", "recorded_at": "2026-11-27T14:00:00-05:00"}
    path = write(tmp_path / "p.csv", rows(early, {}, later, other))
    u = vp.usable(47111, date(2026, 11, 28), path)
    assert (u.price.price_date, u.price.close, u.later) == (date(2026, 11, 25), 150.0, 1)
    assert (u.price.source_name, u.price.source_ref, u.price.recorded_by) == (
        "Synthetic test source",
        "test ref",
        "tester",
    )
    assert vp.usable(47111, date(2026, 11, 20), path).price.close == 140.0  # a close is known at the end of its day
    assert vp.usable(47111, date(2026, 12, 1), path).later == 0
    assert vp.usable(1, date(2026, 11, 28), path).price.price_date == date(2026, 11, 27)  # the early close, 13:00
    with pytest.raises(ValueError, match="no close for CIK 47111 dated on or before 2026-11-19"):
        vp.usable(47111, date(2026, 11, 19), path)
    with pytest.raises(ValueError, match="no close for CIK 2"):
        vp.usable(2, date(2026, 11, 28), path)


@pytest.mark.parametrize(("change", "message"), [
    ({"source_name": " "}, r"every field is required \(missing source_name\)"),
    ({"recorded_by": ""}, "missing recorded_by"),
    ({"close": "0"}, "must be a positive number"),
    ({"close": "nan"}, "must be a positive number"),
    ({"close": "inf"}, "must be a positive number"),
    ({"close": "1,50"}, "could not convert"),
    ({"currency": "CAD"}, "only USD prices"),
    ({"shares_basis": "class_b"}, "only the listed common stock"),
    ({"price_date": "2026-11-28", "recorded_at": "2026-11-29T10:00"}, "2026-11-28 is not an NYSE trading day"),
    ({"price_date": "2026-11-26", "recorded_at": "2026-11-27T10:00"}, "2026-11-26 is not an NYSE trading day"),
    ({"price_date": "2026-11-31"}, "day is out of range"),
    ({"recorded_at": "2026-11-25T15:59:00-05:00"}, "before the 2026-11-25 close"),
    ({"recorded_at": "2026-11-25T15:59"}, "before the 2026-11-25 close"),
    ({"price_date": "2026-11-27", "recorded_at": "2026-11-27T12:30:00-05:00"}, "before the 2026-11-27 close"),
    ({"cik": "HSY"}, "invalid literal"),
])  # fmt: skip
def test_a_bad_row_is_refused_with_its_line(tmp_path, change, message):
    path = write(tmp_path / "p.csv", rows({"price_date": "2026-11-24", "recorded_at": "2026-11-24T17:00"}, change))
    with pytest.raises(ValueError, match=message):
        vp.read_prices(path)
    with pytest.raises(ValueError, match="line 3"):
        vp.read_prices(path)


def test_the_file_itself_is_checked(tmp_path):
    with pytest.raises(ValueError, match=r"does not exist: copy the header from configs/price_input\.example\.csv"):
        vp.read_prices(tmp_path / "none.csv")
    with pytest.raises(ValueError, match="columns must be"):
        vp.read_prices(write(tmp_path / "c.csv", [{k: v for k, v in ROW.items() if k != "currency"}],
                             [f for f in vp.FIELDS if f != "currency"]))  # fmt: skip
    (tmp_path / "r.csv").write_text(",".join(vp.FIELDS) + "\n47111,2026-11-25,150\n")
    with pytest.raises(ValueError, match="line 2: the row has the wrong number of fields"):
        vp.read_prices(tmp_path / "r.csv")
    with pytest.raises(ValueError, match="two rows for CIK 47111 on 2026-11-25"):
        vp.read_prices(write(tmp_path / "d.csv", rows({}, {"close": "151"})))
    assert vp.read_prices(write(tmp_path / "e.csv", [])) == ()


def test_the_committed_example_is_the_header_only_and_the_input_stays_local():
    assert (ROOT / vp.EXAMPLE).read_text() == ",".join(vp.FIELDS) + "\n"  # no price is committed (H3, D-003)
    assert str(vp.PRICES).startswith("data/local/")
    assert "data/local/" in (ROOT / ".gitignore").read_text().splitlines()


def test_the_cli_shows_the_usable_close_or_says_why_not(tmp_path, capsys):
    path = write(tmp_path / "p.csv", rows({}, {"price_date": "2026-12-01", "recorded_at": "2026-12-01T17:00:00-05:00"}))
    args = ["value", "price", "--cik", "47111", "--as-of", "2026-11-28", "--prices", str(path)]
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "close 150.00 USD on 2026-11-25 (common stock)" in out and "source: Synthetic test source, test ref" in out
    assert "1 later row(s) dated after the cutoff ignored" in out and "does not fetch prices" in out
    assert cli.main([*args[:-1], str(tmp_path / "none.csv")]) == cli.EXIT_NOT_FOUND
    assert "no price:" in capsys.readouterr().err
