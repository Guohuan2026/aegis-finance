"""Bank of Canada observations: parsing, the allowlist, revisions and point-in-time reads (D-029).

The fixture is synthetic (invented values in Valet's JSON shape); real snapshots stay local.
"""

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from aegis import cli, macro, market_calendar
from aegis.ingest import boc, snapshot
from aegis.store import db

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/boc_valet_synthetic.json"
CF = ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json"
OVERRIDES = ROOT / "data/curated/overrides.csv"
REAL = sorted((ROOT / "data/raw/boc").glob("*/valet/MANIFEST.json"))
ALLOWED = {"V39079", "FXUSDCAD"}
FIRST = "2026-01-06T12:00:00+00:00"  # capture times for the synthetic snapshots
SECOND = "2026-01-08T12:00:00+00:00"


def assert_point_in_time(frame, as_of: date) -> None:
    """Nothing is usable before its availability; point_in_time rows were captured by the cutoff."""
    cutoff = market_calendar.cutoff_at(as_of).replace(tzinfo=None)
    assert (frame.available_at <= cutoff).all()
    assert (frame[frame.status == "point_in_time"].retrieved_at <= cutoff).all()
    assert (frame[frame.status == "reconstructed"].retrieved_at > cutoff).all()


def revised(tmp_path: Path) -> Path:
    doc = json.loads(FIXTURE.read_text())
    doc["observations"][0]["FXUSDCAD"]["v"] = "9.2223"  # 2025-12-31 revised in the second capture
    path = tmp_path / "revised.json"
    path.write_text(json.dumps(doc))
    return path


def test_parse_keeps_published_strings_as_decimals_and_counts_gaps():
    meta, rows, missing = macro.parse_valet(json.loads(FIXTURE.read_text()))
    assert meta["FXUSDCAD"]["units"] == "Canadian dollars per US dollar"
    assert meta["V39079"]["title"].startswith("Target")
    assert len(rows) == 7 and missing == 1  # FXUSDCAD has no value on 2026-01-02
    assert ("FXUSDCAD", date(2025, 12, 31), Decimal("9.2222")) in rows


def test_load_is_idempotent_and_enforces_the_allowlist_and_capture_time(con):
    report = macro.load_valet(con, FIXTURE, allowed=ALLOWED, retrieved_at=FIRST)
    assert (report.observations_inserted, report.missing_values, report.value_changes) == (7, 1, 0)
    assert macro.load_valet(con, FIXTURE, allowed=ALLOWED, retrieved_at=FIRST).observations_inserted == 0
    assert con.execute("SELECT attribution_text, license_class FROM macro_series WHERE series_id = 'FXUSDCAD'"
                       ).fetchone() == ("Source: Bank of Canada", "attribution_required")  # fmt: skip
    fresh = db.connect()
    with pytest.raises(ValueError, match="allowlist"):
        macro.load_valet(fresh, FIXTURE, allowed={"V39079"}, retrieved_at=FIRST)
    with pytest.raises(ValueError, match="retrieval time unknown"):
        macro.load_valet(fresh, FIXTURE, allowed=ALLOWED)
    with pytest.raises(ValueError, match="after the capture"):
        macro.load_valet(fresh, FIXTURE, allowed=ALLOWED, retrieved_at="2026-01-03T12:00:00+00:00")
    assert fresh.execute("SELECT count(*) FROM macro_obs").fetchone()[0] == 0


def test_a_value_counts_as_published_at_the_next_nyse_close():
    assert macro.available_at(date(2025, 12, 31)) == datetime(2026, 1, 2, 21, 0)  # Jan 1 closed; 16:00 ET = 21:00 UTC
    assert macro.available_at(date(2026, 1, 2)) == datetime(2026, 1, 5, 21, 0)  # Friday -> Monday


def test_reads_respect_availability_and_label_history_before_the_capture(con):
    macro.load_valet(con, FIXTURE, allowed=ALLOWED, retrieved_at=FIRST)
    early = macro.values_as_of(con, date(2026, 1, 2))
    assert_point_in_time(early, date(2026, 1, 2))
    latest = macro.latest_values(con, date(2026, 1, 2)).set_index("series_id")
    assert latest.loc["FXUSDCAD", "value"] == Decimal("9.2222")
    assert latest.loc["V39079", "obs_date"] == date(2025, 12, 31)
    assert set(latest.status) == {"reconstructed"}  # captured 2026-01-06, after this cutoff
    later = macro.latest_values(con, date(2026, 1, 6)).set_index("series_id")
    assert_point_in_time(later.reset_index(), date(2026, 1, 6))
    assert later.loc["FXUSDCAD", "value"] == Decimal("9.3333") and set(later.status) == {"point_in_time"}
    assert macro.values_as_of(con, date(2025, 12, 30)).empty  # nothing published by that close
    assert set(macro.latest_values(con).status) == {"latest"}


@pytest.mark.parametrize("order", ["first_then_second", "second_then_first"])
def test_a_revision_is_kept_logged_and_used_only_after_its_capture(con, tmp_path, order):
    loads = [(FIXTURE, FIRST), (revised(tmp_path), SECOND)]
    for path, stamp in loads if order == "first_then_second" else loads[::-1]:
        macro.load_valet(con, path, allowed=ALLOWED, retrieved_at=stamp)
    assert con.execute("SELECT count(*) FROM data_exception WHERE kind = 'macro_value_change'").fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM macro_obs WHERE series_id = 'FXUSDCAD' AND obs_date = '2025-12-31'"
                       ).fetchone()[0] == 2  # fmt: skip

    def fx_dec31(as_of):
        frame = macro.values_as_of(con, as_of, ["FXUSDCAD"])
        assert_point_in_time(frame, as_of)
        row = frame[frame.obs_date == date(2025, 12, 31)].iloc[0]
        return row.value, row.status

    assert fx_dec31(date(2026, 1, 2)) == (Decimal("9.2222"), "reconstructed")  # earliest capture
    assert fx_dec31(date(2026, 1, 7)) == (Decimal("9.2222"), "point_in_time")
    assert fx_dec31(date(2026, 1, 8)) == (Decimal("9.2223"), "point_in_time")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["observations"][0]["V39079"].update(v="n/a"), "not a number"),
        (lambda d: d["observations"][0]["V39079"].update(v="1.1234567"), "decimals"),
        (lambda d: d["seriesDetail"]["V39079"].pop("dimension"), "keyed by date"),
        (lambda d: d["observations"][0].update(XYZ={"v": "1"}), "without a description"),
        (lambda d: d["observations"].append(d["observations"][0]), "repeated"),
        (lambda d: d.pop("observations"), "not a Valet"),
    ],
)  # fmt: skip
def test_malformed_documents_are_rejected(change, message):
    doc = json.loads(FIXTURE.read_text())
    change(doc)
    with pytest.raises(ValueError, match=message):
        macro.parse_valet(doc)


def snapshot_folder(tmp_path: Path) -> Path:
    """The synthetic document captured through the real snapshot code, so it has a MANIFEST."""
    item = snapshot.Planned(boc.SOURCE, boc.GROUP, boc.observations_url("V39079"), "synthetic.json",
                            boc.LICENSE_CLASS)  # fmt: skip
    snapshot.capture([item], tmp_path / "valet", headers=boc.HEADERS, hosts=boc.HOSTS, pace_seconds=0,
                     fetch=lambda url, headers: (FIXTURE.read_bytes(), url),
                     now=lambda: datetime(2026, 1, 6, 12, tzinfo=UTC), log=lambda s: None)  # fmt: skip
    return tmp_path / "valet/synthetic.json"


def test_build_loads_boc_snapshots_and_macro_reads_them_read_only(tmp_path, capsys):
    plan = tmp_path / "plan.toml"
    plan.write_text('[[boc.series]]\nid = "V39079"\nrole = "policy_rate"\n[[boc.series]]\nid = "FXUSDCAD"\n'
                    'role = "usd_cad"\n')  # fmt: skip
    database = tmp_path / "m.duckdb"
    args = ["build", "--companyfacts", str(CF), "--overrides", str(OVERRIDES), "--db", str(database), "--basis",
            "as_first_reported", "--from-year", "2019", "--ingest-config", str(plan)]  # fmt: skip
    assert cli.main([*args, "--boc", str(snapshot_folder(tmp_path))]) == 0
    assert "synthetic.json: 7 observations, 0 changed" in capsys.readouterr().out
    assert cli.main(["macro", "--db", str(database), "--as-of", "2026-01-02"]) == 0
    out = capsys.readouterr().out
    assert "reconstructed" in out and "Source: Bank of Canada" in out and "not for trading" in out
    unlisted = tmp_path / "loose.json"
    unlisted.write_bytes(FIXTURE.read_bytes() + b" ")  # new bytes, no MANIFEST next to it
    assert cli.main([*args, "--boc", str(unlisted)]) == cli.EXIT_NOT_FOUND
    assert "retrieval time unknown" in capsys.readouterr().err
    empty = tmp_path / "e.duckdb"
    db.connect(empty).close()
    assert cli.main(["macro", "--db", str(empty)]) == cli.EXIT_NOT_FOUND


@pytest.mark.skipif(not REAL, reason="real Bank of Canada snapshots are local only (data/raw is not committed)")
def test_real_snapshot_loads_cleanly(con):
    from aegis.ingest import plan as ingest_plan

    allowed = ingest_plan.load(ROOT / "configs/ingest.toml").series_ids
    folder = REAL[0].parent
    for path in sorted(folder.glob("*.json")):
        if path.name != "MANIFEST.json":
            macro.load_valet(con, path, allowed=allowed, **db.manifest_entry(path))
    assert {r[0] for r in con.execute("SELECT DISTINCT series_id FROM macro_obs").fetchall()} == allowed
    first = con.execute("SELECT min(obs_date) FROM macro_obs").fetchone()[0]
    assert first >= date(2019, 1, 1)
    assert_point_in_time(macro.values_as_of(con, date(2025, 12, 31)), date(2025, 12, 31))


@pytest.mark.network
def test_live_valet_response_has_the_expected_shape():
    body, final = snapshot.http_get(boc.observations_url("V39079") + "?recent=2", boc.HEADERS)
    snapshot.check_url(final, boc.HOSTS)
    meta, rows, _ = macro.parse_valet(json.loads(body))
    assert set(meta) == {"V39079"} and rows
