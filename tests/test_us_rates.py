"""US rates from their own publishers: the Federal Reserve Board's H.15 file and the US Treasury's HQM file (D-236).

Every rate here is invented; only the layouts are the publishers'. Real snapshots stay local.
"""

import dataclasses
import io
import json
import time as clock
import warnings
import zipfile
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest
import xlrd

from aegis import cli, macro, market_calendar
from aegis.ingest import frb, snapshot, ust
from aegis.ingest import plan as ingest_plan
from aegis.ingest.plan import Series
from aegis.store import db
from aegis.valuation import wacc

ROOT = Path(__file__).resolve().parents[1]
CF = ROOT / "tests/fixtures/hsy_companyfacts_trimmed.json"
HQM = ROOT / "tests/fixtures/hqm_synthetic.xls"  # invented rates: 20 + maturity / 10 + months since 2024 / 100
REAL_FRB = sorted((ROOT / "data/raw/frb").glob("*/h15/FRB_h15_xml.zip"))
REAL_UST = sorted((ROOT / "data/raw/ust").glob("*/hqm/hqm_24_28.xls"))
PLAN = ingest_plan.load(ROOT / "configs/ingest.toml")
TEN = Series("DGS10", "ust_cmt_10y", "RIFLGFCY10_N.B", "10-year Treasury constant maturity")
FUNDS = Series("DFF", "fed_funds_effective", "RIFSPFF_N.D", "Federal funds")
CORPORATE = Series("HQMCB10YR", "hqm_corporate_spot_10y", maturity=10.0)
YEARS = ust.years("hqm_24_28.xls")
START = date(2026, 11, 23)
LATE = "2026-12-23T23:44:20+00:00"  # captured after every cutoff used here
SOON = "2026-11-27T21:30:00+00:00"  # captured on Friday 27 November at 16:30 Eastern
TEN_VALUES = {"2026-11-20": "9.01", "2026-11-23": "9.23", "2026-11-24": "9.24", "2026-11-25": "9.25",
              "2026-11-26": None, "2026-11-27": "9.27"}  # fmt: skip
FUNDS_VALUES = {"2026-11-24": "8.24", "2026-11-25": "8.25", "2026-11-26": "8.26"}


def block(series: Series, values: dict, freq="9", unit="Percent:_Per_Year") -> str:
    """One H.15 series as the Board writes it; None is a day without data."""
    words = {"Short Description": series.title, "Long Description": f"Long  text, {series.id}"}
    notes = "".join(
        f"<common:Annotation><common:AnnotationType>{kind}</common:AnnotationType>"
        f"<common:AnnotationText>{text}</common:AnnotationText></common:Annotation>"
        for kind, text in words.items()
    )
    days = "".join(
        f'<frb:Obs OBS_STATUS="{"A" if value else "ND"}" OBS_VALUE="{value or -9999}" TIME_PERIOD="{day}" />'
        for day, value in values.items()
    )
    return (
        f'<kf:Series FREQ="{freq}" SERIES_NAME="{series.name}" UNIT="{unit}" UNIT_MULT="1">'
        f"<frb:Annotations>{notes}</frb:Annotations>{days}</kf:Series>"
    )


OTHER = block(Series("X", "x", "RIFLGFCY20_N.B", "20-year Treasury constant maturity"), {"2026-11-24": "7.77"})
GOOD = OTHER + block(TEN, TEN_VALUES) + block(FUNDS, FUNDS_VALUES, freq="8")


def package(blocks: str = GOOD, *, member="H15_data.xml", copies=1, prolog="", flags=("false",)) -> bytes:
    tests = "".join(f"<message:Test>{flag}</message:Test>" for flag in flags)
    text = (
        f'<?xml version="1.0" encoding="UTF-8"?>{prolog}<message:MessageGroup xmlns:message="m" xmlns:common="c" '
        f'xmlns:frb="f"><message:Header><message:ID>H15</message:ID>{tests}'
        f'</message:Header><frb:DataSet id="H15" xmlns:kf="k">{blocks}</frb:DataSet></message:MessageGroup>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z, warnings.catch_warnings():
        warnings.simplefilter("ignore")  # zipfile warns of a name given twice
        for _ in range(copies):
            z.writestr(zipfile.ZipInfo(member), text)
    return buffer.getvalue()


@pytest.fixture
def h15(tmp_path) -> Path:
    path = tmp_path / "h15.zip"
    path.write_bytes(package())
    return path


@pytest.fixture
def hqm(tmp_path) -> Path:
    """The invented rates under Treasury's name for the file of 2024 to 2028."""
    path = tmp_path / "hqm_24_28.xls"
    path.write_bytes(HQM.read_bytes())
    return path


def load(con, path, retrieved_at=LATE, series=(TEN, FUNDS)) -> macro.MacroLoadReport:
    return macro.load_h15(con, path, series=series, start=START, retrieved_at=retrieved_at)


def assert_point_in_time(frame, as_of: date) -> None:
    """Nothing is usable before its availability; point_in_time rows were captured by the cutoff."""
    cutoff = market_calendar.cutoff_at(as_of).replace(tzinfo=None)
    assert (frame.available_at <= cutoff).all()
    assert (frame[frame.status == "point_in_time"].retrieved_at <= cutoff).all()
    assert (frame[frame.status == "reconstructed"].retrieved_at > cutoff).all()


# ---- when a rate counts as published -----------------------------------------------------------------


def test_the_boards_closing_days_are_those_of_its_calendar():
    """K.8, read on 2026-12-23: the Board also closes on the Friday before a Saturday holiday."""
    listed = {
        2026: ["01-01", "01-19", "02-16", "05-25", "06-19", "07-03", "09-07", "10-12", "11-11", "11-26", "12-25"],
        2027: ["01-01", "01-18", "02-15", "05-31", "06-18", "07-05", "09-06", "10-11", "11-11", "11-25", "12-24",
               "12-31"],
        2028: ["01-17", "02-21", "05-29", "06-19", "07-04", "09-04", "10-09", "11-10", "11-23", "12-25"],
    }  # fmt: skip
    for year, days in listed.items():
        assert sorted(market_calendar.board_closed(year)) == [date.fromisoformat(f"{year}-{d}") for d in days]
    assert date(2025, 1, 9) in market_calendar.board_closed(2025)  # the day of mourning for President Carter
    assert date(2020, 6, 19) not in market_calendar.board_closed(2020)  # before Juneteenth was a federal holiday


def first_close_after(moment: datetime) -> datetime:
    day = moment.astimezone(market_calendar.ET).date()
    while not (market_calendar.is_trading_day(day) and market_calendar.close_at(day) > moment):
        day += timedelta(days=1)
    return market_calendar.close_at(day)


def test_an_h15_rate_is_usable_at_the_first_close_after_the_boards_posting_and_not_before():
    for n in range(3285):  # every day of 2019 to 2027
        day = date(2019, 1, 1) + timedelta(days=n)
        posted = market_calendar.first_board_day_after(day)
        moment = datetime.combine(posted, time(16, 15), tzinfo=market_calendar.ET)
        assert posted > day and macro.available_at(day, frb.SOURCE).replace(tzinfo=UTC) == first_close_after(moment)


@pytest.mark.parametrize(
    ("observed", "usable"),
    [
        ("2026-11-24", "2026-11-27T18:00"),  # posted Wednesday 16:15; Thanksgiving; Friday closes at 13:00
        ("2026-11-25", "2026-11-30T21:00"),  # posted Friday 16:15, after that day's 13:00 close
        ("2026-10-09", "2026-10-14T20:00"),  # Columbus Day: NYSE trades, the Board is closed
        ("2026-11-10", "2026-11-13T21:00"),  # Veterans Day: the same
        ("2026-04-02", "2026-04-06T20:00"),  # Good Friday: the Board posts, NYSE is closed
        ("2028-11-09", "2028-11-14T21:00"),  # Friday 10 November 2028: the Board closes for a Saturday holiday
        ("2026-12-19", "2026-12-22T21:00"),  # a Saturday value of the 7-day federal funds series
    ],
)  # fmt: skip
def test_h15_dates_around_holidays(observed, usable):
    assert macro.available_at(date.fromisoformat(observed), frb.SOURCE) == datetime.fromisoformat(usable)


def test_a_monthly_rate_is_usable_from_the_first_close_after_the_15th_of_the_next_month():
    for n in range(48):  # 2024 to 2027
        month = date(2024 + n // 12, n % 12 + 1, 1)
        following = date(2024 + (n + 1) // 12, (n + 1) % 12 + 1, 15)
        end_of_day = datetime.combine(following, time(23, 59), tzinfo=market_calendar.ET)
        assert macro.available_at(month, ust.SOURCE).replace(tzinfo=UTC) == first_close_after(end_of_day)
    assert macro.available_at(date(2026, 10, 1), ust.SOURCE) == datetime(2026, 11, 16, 21, 0)  # the 15th: a Sunday


# ---- the Board's H.15 file ---------------------------------------------------------------------------


def test_h15_keeps_the_published_strings_and_the_boards_own_words():
    meta, rows, missing = macro.parse_h15(package(), (TEN, FUNDS), START)
    assert meta["DGS10"] == {"title": "10-year Treasury constant maturity", "description": "Long text, DGS10",
                             "units": "Percent", "frequency": "business daily"}  # fmt: skip
    assert meta["DFF"]["frequency"] == "daily" and set(meta) == {"DGS10", "DFF"}  # the 20-year series is not planned
    assert ("DGS10", date(2026, 11, 24), Decimal("9.24")) in rows and len(rows) == 7 and missing == 1
    assert min(d for _, d, _ in rows) >= START


def test_reads_use_only_what_was_posted_and_label_history_before_the_capture(con, h15):
    report = load(con, h15)
    assert (report.series, report.observations_inserted, report.missing_values) == (("DGS10", "DFF"), 7, 1)
    assert load(con, h15) == macro.MacroLoadReport(report.snapshot_id, (), 0, 0, 0)  # the same bytes again
    for as_of, ten, funds in ((date(2026, 11, 28), "2026-11-24", "2026-11-24"),  # Saturday: Friday's 13:00 close
                              (date(2026, 11, 30), "2026-11-25", "2026-11-26"),
                              (date(2026, 12, 1), "2026-11-27", "2026-11-26")):  # fmt: skip
        frame = macro.values_as_of(con, as_of)
        assert_point_in_time(frame, as_of)
        latest = macro.latest_values(con, as_of).set_index("series_id")
        assert [str(latest.loc[s, "obs_date"]) for s in ("DGS10", "DFF")] == [ten, funds]
        assert set(latest.status) == {"reconstructed"} and set(latest.source) == {"frb.h15"}
    assert macro.values_as_of(con, date(2026, 11, 24)).empty  # Monday's rate is posted Tuesday, after the close
    assert set(macro.latest_values(con).status) == {"latest"}
    assert con.execute("SELECT DISTINCT license_class, attribution_text FROM macro_series").fetchall() == [
        ("public_domain", "Source: Board of Governors of the Federal Reserve System")]  # fmt: skip


def test_a_revised_rate_is_kept_logged_and_used_only_after_its_capture(con, h15, tmp_path):
    early = tmp_path / "early.zip"
    early.write_bytes(package(block(TEN, {**TEN_VALUES, "2026-11-24": "9.20"})))
    load(con, early, SOON, (TEN,))
    assert load(con, h15, LATE, (TEN,)).value_changes == 1
    (detail,) = con.execute("SELECT detail FROM data_exception WHERE kind = 'macro_value_change'").fetchone()
    assert detail.startswith("frb.h15 DGS10 2026-11-24:") and "has 9.24" in detail and "had 9.20" in detail

    def tuesday(as_of):
        frame = macro.values_as_of(con, as_of, ["DGS10"])
        assert_point_in_time(frame, as_of)
        row = frame[frame.obs_date == date(2026, 11, 24)].iloc[0]
        return row.value, row.status

    assert tuesday(date(2026, 11, 27)) == (Decimal("9.20"), "reconstructed")  # captured at 16:30, after the 13:00 close
    assert tuesday(date(2026, 11, 30)) == (Decimal("9.20"), "point_in_time")
    assert tuesday(date(2026, 12, 24)) == (Decimal("9.24"), "point_in_time")


def test_a_changed_plan_loads_the_rest_of_the_same_file(con, h15):
    assert load(con, h15, series=(TEN,)).series == ("DGS10",)
    assert load(con, h15).series == ("DFF",) and load(con, h15).series == ()  # a series planned later
    earlier = macro.load_h15(con, h15, series=(TEN, FUNDS), start=date(2026, 11, 1), retrieved_at=LATE)
    assert (earlier.series, earlier.observations_inserted, earlier.value_changes) == (("DGS10",), 1, 0)
    counts = con.execute("SELECT series_id, count(*) FROM macro_obs GROUP BY 1").fetchall()
    assert load(con, h15).observations_inserted == 0 and dict(counts) == {"DGS10": 5, "DFF": 3}


def test_a_file_is_not_read_without_planned_series_or_beyond_the_size_limit(con, h15, hqm, monkeypatch):
    with pytest.raises(ValueError, match=r"the download plan names no frb\.h15 series"):
        load(con, h15, series=())
    with pytest.raises(ValueError, match=r"the download plan names no ust\.hqm series"):
        macro.load_hqm(con, hqm, series=(), retrieved_at=LATE)
    with pytest.raises(ValueError, match="retrieval time unknown"):
        load(con, h15, retrieved_at="")
    with pytest.raises(ValueError, match="observations dated after the capture"):
        load(con, h15, retrieved_at="2026-11-26T12:00:00+00:00")
    monkeypatch.setattr(macro, "H15_MAX_BYTES", 100)
    with pytest.raises(ValueError, match=r"H15_data\.xml unpacks to more than 100 bytes"):
        load(con, h15)
    assert not con.execute("SELECT * FROM source_snapshot").fetchall()


def test_one_id_has_one_source(con, h15):
    con.execute("INSERT INTO macro_series VALUES ('DGS10', 'fred', 't', '', 'Percent', '', 'x', 'x', '', 'old')")
    with pytest.raises(ValueError, match=r"DGS10 is already stored from fred, not frb\.h15; rebuild the database"):
        load(con, h15)
    assert con.execute("SELECT count(*) FROM macro_obs").fetchone() == (0,)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"not a zip", "not the Board's H.15 package: BadZipFile"),
        (package(member="H8_data.xml"), "0 files named H15_data.xml"),
        (package(copies=2), "2 files named H15_data.xml"),
        (package(GOOD + "<kf:Series>"), "not the Board's H.15 package: ExpatError"),
        (package(GOOD.replace(' OBS_STATUS="ND"', "")), "not the Board's H.15 package: KeyError: 'OBS_STATUS'"),
        (package(prolog='<!DOCTYPE a [<!ENTITY b "c">]>'), "declares a document type"),
        (package(flags=["true"]), r"must say once that it is not a test; it says \['true'\]"),
        (package(flags=[]), r"must say once that it is not a test; it says \[\]"),
        (package(flags=["false", "false"]), "must say once that it is not a test"),
        (package(OTHER + block(FUNDS, FUNDS_VALUES, freq="8")), "DGS10: the file has no series RIFLGFCY10_N.B"),
        (package(GOOD + block(TEN, TEN_VALUES)), "RIFLGFCY10_N.B: in the file twice"),
        (package(GOOD.replace("10-year Treasury", "20-year Treasury")), "titles RIFLGFCY10_N.B '20-year Treasury"),
        (package(GOOD.replace("Long Description", "Notes")), "DGS10: the file does not describe RIFLGFCY10_N.B"),
        (package(GOOD.replace("Percent:_Per_Year", "Index:_1973")), "not a business daily series in percent a year"),
        (package(GOOD.replace('UNIT_MULT="1"', 'UNIT_MULT="100"')), "not a business daily series in percent a year"),
        (package(GOOD.replace('FREQ="9"', 'FREQ="8"')), "RIFLGFCY10_N.B: not a business daily series"),
        (package(GOOD.replace('FREQ="8"', 'FREQ="9"')), "RIFSPFF_N.D: not a daily series"),
        (package(GOOD.replace('"9.24"', '"-9999"')), "DGS10 2026-11-24: status 'A' with value '-9999'"),
        (package(GOOD.replace('"9.24"', '"-9999.00"')), "DGS10 2026-11-24: '-9999.00' is not a plausible rate"),
        (package(GOOD.replace('"9.24"', '"924"')), "DGS10 2026-11-24: '924' is not a plausible rate"),
        (package(GOOD.replace('"-9999"', '"9.26"')), "DGS10 2026-11-26: status 'ND' with value '9.26'"),
        (package(GOOD.replace('"ND"', '"E"')), "DGS10 2026-11-26: status 'E'"),
        (package(GOOD.replace('"A" OBS_VALUE="9.24"', '"E" OBS_VALUE="9.24"')), "status 'E' with value '9.24'"),
        (package(GOOD.replace('"9.24"', '"n/a"')), "DGS10 2026-11-24: value 'n/a' is not a number"),
        (package(GOOD.replace("2026-11-25", "2026-11-24")), "DGS10 2026-11-24: 2026-11-25 expected"),  # repeated
        (package(GOOD.replace("2026-11-23", "2026-11-24")), "DGS10 2026-11-24: 2026-11-23 expected"),  # left out
        (package(block(TEN, {"2026-11-21": "9.21", "2026-11-22": "9.22"})), "DGS10 2026-11-21: a weekday expected"),
        (package(block(FUNDS, {"2026-11-27": "8.27", "2026-11-30": "8.30"}, freq="8")),
         "DFF 2026-11-30: 2026-11-28 expected"),
        (package(block(TEN, {"2026-11-19": "9.19", "2026-11-20": "9.20"}) + block(FUNDS, FUNDS_VALUES, freq="8")),
         "DGS10: RIFLGFCY10_N.B has no value since 2026-11-23"),
    ],
)  # fmt: skip
def test_an_h15_file_with_anything_unexpected_is_refused_whole(con, tmp_path, raw, message):
    path = tmp_path / "h15.zip"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match=message):
        load(con, path)
    assert not con.execute("SELECT snapshot_id FROM macro_obs UNION SELECT snapshot_id FROM source_snapshot").fetchall()


# ---- Treasury's HQM file -----------------------------------------------------------------------------


def test_the_hqm_file_gives_the_planned_maturity_month_by_month(con, hqm):
    one_year = dataclasses.replace(CORPORATE, id="Y1", maturity=1.0)
    meta, rows, _ = macro.parse_hqm(HQM.read_bytes(), (CORPORATE, one_year), YEARS)
    ten = [(d, v) for s, d, v in rows if s == "HQMCB10YR"]
    assert len(ten) == 35 and ten[0] == (date(2024, 1, 1), Decimal("21.0"))
    assert ten[33:] == [(date(2026, 10, 1), Decimal("21.33")), (date(2026, 11, 1), Decimal("21.34"))]
    assert ("Y1", date(2026, 11, 1), Decimal("20.44")) in rows  # another row of the curve
    assert meta["HQMCB10YR"]["title"] == "HQM corporate bond spot rate, 10.0 years"
    assert macro.load_hqm(con, hqm, series=(CORPORATE,), retrieved_at=LATE).observations_inserted == 35
    assert macro.load_hqm(con, hqm, series=(CORPORATE,), retrieved_at=LATE).observations_inserted == 0
    for as_of, month in ((date(2026, 11, 28), 10), (date(2026, 12, 15), 10), (date(2026, 12, 16), 11)):
        frame = macro.latest_values(con, as_of)
        assert_point_in_time(frame, as_of)
        assert frame.obs_date[0] == date(2026, month, 1) and frame.units[0] == "Percent"
    fresh = db.connect()
    with pytest.raises(ValueError, match="observations dated after the capture"):  # November is not over
        macro.load_hqm(fresh, hqm, series=(CORPORATE,), retrieved_at="2026-11-29T12:00:00+00:00")


def test_an_hqm_file_must_hold_the_years_its_name_gives(con, hqm):
    assert (YEARS, ust.years("hqm_99_03.xls")) == (tuple(range(2024, 2029)), tuple(range(1999, 2004)))
    for name in ("hqm_24_25.xls", "hqm_24_29.xls", "hqm_28_24.xls", "hqmeom_24_28.xls", HQM.name):
        with pytest.raises(ValueError, match="not a monthly average HQM spot-rate file"):
            ust.years(name)
    with pytest.raises(ValueError, match="not a monthly average HQM spot-rate file"):
        macro.load_hqm(con, HQM, series=(CORPORATE,), retrieved_at=LATE)
    with pytest.raises(ValueError, match="the year headings are not 2019 to 2023, as the file's name says"):
        macro.load_hqm(con, hqm.rename(hqm.with_name("hqm_19_23.xls")), series=(CORPORATE,), retrieved_at=LATE)
    assert not con.execute("SELECT * FROM source_snapshot").fetchall()


class Sheet:
    """The fixture's cells, changed as a test asks, behind the three calls the reader makes."""

    def __init__(self, change):
        real = xlrd.open_workbook(HQM).sheet_by_index(0)
        self.grid = [real.row_values(r) for r in range(real.nrows)]
        change(self.grid)
        self.nrows = len(self.grid)

    def row_values(self, r):
        return list(self.grid[r])

    def cell_type(self, r, c):
        value = self.grid[r][c]
        return xlrd.XL_CELL_NUMBER if isinstance(value, float) else xlrd.XL_CELL_TEXT if value else xlrd.XL_CELL_EMPTY


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda g: g[1].__setitem__(0, "End of Month Spot Rates, Percent"), "other titles or maturities"),
        (lambda g: g[0].__setitem__(0, "Par Yields"), "other titles or maturities"),
        (lambda g: g.insert(20, list(g[20])), "other titles or maturities"),
        (lambda g: g[25].__setitem__(0, 10.5), "other titles or maturities"),
        (lambda g: g[3].__setitem__(14, "2026"), "the year headings are not 2024 to 2028"),
        (lambda g: g[3].__setitem__(2, ""), "the year headings are not 2024 to 2028"),
        (lambda g: g[4].__setitem__(2, "Feb"), "unexpected month headings"),
        (lambda g: [row.pop() for row in g], "the year headings are not 2024 to 2028"),
        (lambda g: g[25].__setitem__(20, ""), "HQMCB10YR 2025-08: a value after a blank month"),
        (lambda g: g[25].__setitem__(20, "9.9 r"), "HQMCB10YR 2025-07: not a number"),
        (lambda g: g[25].__setitem__(20, 9.12345678), "more than 6 decimals"),
        (lambda g: g[25].__setitem__(20, 912.0), "HQMCB10YR 2025-07: '912.0' is not a plausible rate"),
        (lambda g: g[25].__setitem__(slice(2, None), [""] * 60), "no value for maturity 10.0"),
    ],
)  # fmt: skip
def test_an_hqm_file_with_another_layout_is_refused(monkeypatch, change, message):
    sheet = Sheet(change)
    book = SimpleNamespace(nsheets=1, sheet_by_index=lambda n: sheet)
    monkeypatch.setattr(macro.xlrd, "open_workbook", lambda **_: book)
    with pytest.raises(ValueError, match=message):
        macro.parse_hqm(b"", (CORPORATE,), YEARS)
    book.nsheets = 2
    with pytest.raises(ValueError, match="expected one sheet, found 2"):
        macro.parse_hqm(b"", (CORPORATE,), YEARS)


@pytest.mark.parametrize("raw", [b"", b"PK\x03\x04 an .xlsx", HQM.read_bytes()[:20_000]])
def test_a_damaged_hqm_file_is_refused_in_one_line(raw):
    with pytest.raises(ValueError, match=r"not a readable \.xls file") as caught:
        macro.parse_hqm(raw, (CORPORATE,), YEARS)
    assert "\n" not in str(caught.value)


# ---- the plan, the download and the commands ---------------------------------------------------------


def test_the_committed_plan_names_five_us_rates_and_two_files():
    assert {s.id: s.name for s in PLAN.frb_series} == {"DGS2": "RIFLGFCY02_N.B", "DGS5": "RIFLGFCY05_N.B",
                                                       "DGS10": "RIFLGFCY10_N.B", "DFF": "RIFSPFF_N.D"}  # fmt: skip
    assert [(s.id, s.maturity) for s in PLAN.ust_series] == [("HQMCB10YR", 10.0)]
    assert PLAN.items("frb") == {"h15": [frb.planned()]}
    assert PLAN.items("ust") == {"hqm": [ust.planned("hqm_24_28.xls")]}
    assert PLAN.frb_start == date(2019, 1, 1) and TEN in PLAN.frb_series and FUNDS in PLAN.frb_series


FRB_PLAN = ('[frb]\nstart_date = "2026-11-23"\n[[frb.series]]\nid = "DGS10"\nname = "RIFLGFCY10_N.B"\n'
            'title = "10-year Treasury constant maturity"\nrole = "ust_cmt_10y"\n')  # fmt: skip
UST_PLAN = '[ust]\nfiles = ["hqm_24_28.xls"]\n[[ust.series]]\nid = "HQMCB10YR"\nmaturity = 10.0\nrole = "hqm_10y"\n'


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("[fred]\n", "unknown keys"),
        (FRB_PLAN.replace('start_date = "2026-11-23"\n', ""), "frb.start_date is required"),
        (FRB_PLAN.replace("RIFLGFCY10_N.B", "DGS10"), "name must be the Board's for a daily H.15 series"),
        (FRB_PLAN.replace("RIFLGFCY10_N.B", "RIFLGFCY10_N.WF"), "name must be the Board's for a daily H.15 series"),
        (FRB_PLAN.replace('title = "10-year Treasury constant maturity"\n', ""), "title must be the Board's"),
        (FRB_PLAN + 'maturity = 10.0\n', "unknown keys"),
        (FRB_PLAN + FRB_PLAN.partition("\n[")[2].join(("[", "")).replace("DGS10", "TEN").replace("ust_cmt", "x"),
         "duplicate frb.series names"),
        (FRB_PLAN + UST_PLAN.replace("HQMCB10YR", "DGS10"), "duplicate series ids"),
        (FRB_PLAN + UST_PLAN.replace("hqm_10y", "ust_cmt_10y"), "duplicate series roles"),
        (UST_PLAN.replace("hqm_24_28", "hqmeom_24_28"), "not a monthly average HQM spot-rate file"),
        (UST_PLAN.replace("hqm_24_28", "hqm_24_27"), "not a monthly average HQM spot-rate file"),
        (UST_PLAN.replace('"hqm_24_28.xls"', "2428"), "ust.files: expected a list of file names"),
        (UST_PLAN.replace("maturity = 10.0", "maturity = 10.2"), "steps of 0.5"),
        (UST_PLAN.replace('files = ["hqm_24_28.xls"]\n', ""), "need each other"),
        ('[ust]\nfiles = ["hqm_24_28.xls"]\n', "need each other"),
        (UST_PLAN.replace('"hqm_24_28.xls"', '"hqm_24_28.xls", "hqm_24_28.xls"'), "duplicate ust.files"),
    ],
)  # fmt: skip
def test_plans_with_a_wrong_us_rate_are_rejected(tmp_path, body, message):
    path = tmp_path / "p.toml"
    path.write_text(body)
    with pytest.raises(ValueError, match=message):
        ingest_plan.load(path)
    with pytest.raises(ValueError, match="not a monthly average HQM spot-rate file"):
        ust.planned("hqm_qh_pars.xls")


def test_ingest_build_and_macro_end_to_end(tmp_path, monkeypatch, capsys):
    """One request per file with no personal data; then the build loads both and the rates reach the WACC."""
    bodies, calls = {frb.URL: package(), ust.FOLDER + "hqm_24_28.xls": HQM.read_bytes()}, []

    def net(url, headers):
        calls.append((url, headers))
        return bodies[url], url

    monkeypatch.setattr(snapshot, "http_get", net)
    monkeypatch.setattr(clock, "sleep", lambda s: None)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    provenance = cli._provenance
    monkeypatch.setattr(cli, "_provenance", lambda path: {**provenance(path), "retrieved_at": LATE})
    plan, database = tmp_path / "p.toml", tmp_path / "m.duckdb"
    roots = f'raw_root = "{tmp_path / "raw"}"\nmanifest_root = "{tmp_path / "manifests"}"\n'
    plan.write_text(roots + FRB_PLAN + UST_PLAN)
    assert cli.main(["ingest", "--config", str(plan)]) == 0
    agent = {"User-Agent": "aegis-finance/0.1 (educational research)", "Accept-Encoding": "identity"}
    assert calls == [(url, agent) for url in bodies]
    day = datetime.now(UTC).date().isoformat()
    board, treasury = tmp_path / f"raw/frb/{day}/h15/FRB_h15_xml.zip", tmp_path / f"raw/ust/{day}/hqm/hqm_24_28.xls"
    entry = json.loads((tmp_path / f"manifests/frb/{day}/h15.json").read_text())["files"]["FRB_h15_xml.zip"]
    assert (entry["source"], entry["license_class"], entry["url"]) == ("frb.h15", "public_domain", frb.URL)
    build = ["build", "--companyfacts", str(CF), "--db", str(database), "--basis", "as_first_reported", "--from-year",
             "2023", "--ingest-config", str(plan)]  # fmt: skip
    capsys.readouterr()
    cli.main([*build, "--frb", str(board), "--ust", str(treasury)])
    out = capsys.readouterr().out
    assert "FRB_h15_xml.zip: 4 observations, 0 changed" in out and "hqm_24_28.xls: 35 observations, 0 changed" in out
    assert cli.main(["macro", "--db", str(database), "--as-of", "2026-11-28"]) == 0
    out = capsys.readouterr().out
    assert "Source: Board of Governors of the Federal Reserve System (H.15 Selected Interest Rates)." in out
    assert "Source: U.S. Department of the Treasury (HQM corporate bond yield curve" in out and "FRED" not in out
    assert "Bank of Canada" not in out and "reconstructed: captured after this date" in out
    con = duckdb.connect(str(database), read_only=True)
    rates = wacc.market_rates(macro.latest_values(con, date(2026, 11, 28), (wacc.RF, wacc.KD)))
    assert rates == {"DGS10": (pytest.approx(0.0924), date(2026, 11, 24)),
                     "HQMCB10YR": (pytest.approx(0.2133), date(2026, 10, 1))}  # fmt: skip
    con.close()
    board.write_bytes(b"changed on disk")
    assert cli.main([*build, "--frb", str(board)]) == cli.EXIT_NOT_FOUND
    assert "sha256" in capsys.readouterr().err


def test_macro_on_a_database_without_rate_tables_says_what_to_run(tmp_path, capsys):
    path = tmp_path / "old.duckdb"
    duckdb.connect(str(path)).close()
    assert cli.main(["macro", "--db", str(path)]) == cli.EXIT_NOT_FOUND
    assert "run `aegis build` with `--boc`, `--frb` or `--ust` first" in capsys.readouterr().err


# ---- the real files ----------------------------------------------------------------------------------


@pytest.mark.skipif(not (REAL_FRB and REAL_UST), reason="real rate files are local only (data/raw is not committed)")
def test_the_real_files_give_the_rates_of_the_approved_reports(con):
    """At the approved cutoff: the same values and dates the reports and the run log recorded on 2026-11-28."""
    board, treasury = REAL_FRB[0], REAL_UST[0]
    macro.load_h15(con, board, series=PLAN.frb_series, start=PLAN.frb_start, **db.manifest_entry(board))
    macro.load_hqm(con, treasury, series=PLAN.ust_series, **db.manifest_entry(treasury))
    as_of = date(2026, 11, 28)
    assert_point_in_time(macro.values_as_of(con, as_of), as_of)
    latest = macro.latest_values(con, as_of, ("DGS10", "DFF", "HQMCB10YR"))
    assert {r.series_id: (float(r.value), str(r.obs_date)) for r in latest.itertuples()} == {
        "DGS10": (4.91, "2026-11-24"), "DFF": (3.88, "2026-11-24"), "HQMCB10YR": (6.02, "2026-10-01")}  # fmt: skip
    counts = dict(con.execute(
        "SELECT series_id, count(*) FROM macro_obs WHERE obs_date <= '2026-11-26' GROUP BY 1").fetchall())  # fmt: skip
    assert counts == {"DFF": 2887, "DGS10": 1976, "DGS5": 1976, "DGS2": 1976, "HQMCB10YR": 35}


@pytest.mark.network
@pytest.mark.parametrize("source", ["frb", "ust"])
def test_the_live_files_still_have_the_expected_layout(source):
    module = {"frb": frb, "ust": ust}[source]
    ((item,),) = PLAN.items(source).values()
    body, final = snapshot.http_get(item.url, module.HEADERS)
    snapshot.check_url(final, module.HOSTS)
    parsed = macro.parse_h15(body, PLAN.frb_series, PLAN.frb_start) if source == "frb" else macro.parse_hqm(
        body, PLAN.ust_series, YEARS)  # fmt: skip
    assert parsed[1]
