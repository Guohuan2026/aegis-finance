"""Macro series with point-in-time reads: the Bank of Canada (D-029), and the US rates from their own publishers,
the Federal Reserve Board's H.15 release and the US Treasury's HQM corporate curve (D-236).

Every snapshot keeps its own rows, so a value revised between two captures sits beside the old one and
the change is logged in `data_exception`; nothing is overwritten. Two times bound when a value may be
used:

- `available_at`: the close of the first NYSE session after the day the value counts as posted, on the
  project's one cutoff clock (D-022). No file records its posting times, so each source has a rule
  (`SOURCES`), not a recorded time:
  - Bank of Canada: the observation date. FX rates are published the same evening and the policy-rate
    series the next business day.
  - H.15: the Board's next business day. The release comes out at 16:15 Eastern, after the NYSE close.
  - HQM: the 15th of the next month, an assumption: Treasury states no timetable.
- `retrieved_at`: when the snapshot holding the value was captured, the earliest time we know it.

`values_as_of(con, as_of=D)` picks, for each series and date with `available_at` at or before the
close of D, the value from the latest capture at or before that close (`point_in_time`). Where every
capture is later, which is all history before our first download, it uses the earliest capture and
labels it `reconstructed`. Values are stored as published, with no transformation.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.parsers import expat

import duckdb
import pandas as pd
import xlrd

from aegis import market_calendar
from aegis.ingest import boc, frb, ust
from aegis.ingest.plan import Series
from aegis.store.db import VALUE_SCALE

NOTES = {
    "FXUSDCAD": "indicative daily average rate, not for trading",
    "BD.CDN.2YR.DQ.YLD": "a benchmark bond's yield, not a fitted curve",
    "BD.CDN.5YR.DQ.YLD": "a benchmark bond's yield, not a fitted curve",
    "BD.CDN.10YR.DQ.YLD": "a benchmark bond's yield, not a fitted curve",
    "DFF": "effective federal funds rate (7-day series), not the target range",
    "HQMCB10YR": "monthly HQM corporate spot rate: a benchmark, not Hershey's borrowing cost",
}
VALUE_COLUMNS = ("series_id", "title", "units", "obs_date", "value", "available_at", "retrieved_at", "snapshot_id",
                 "source", "status")  # fmt: skip
_EPOCH = datetime(1970, 1, 1)


def _month_end(month: date) -> date:
    return (month.replace(day=1) + timedelta(days=31)).replace(day=1) - timedelta(days=1)


@dataclass(frozen=True)
class Source:
    license_class: str
    attribution: str
    detail: str
    terms_url: str
    posted: Callable[[date], date]  # the day an observation counts as posted: a rule, not a recorded time
    ends: Callable[[date], date] = lambda day: day  # the last day an observation describes


SOURCES = {
    boc.SOURCE: Source(boc.LICENSE_CLASS, "Source: Bank of Canada", "Valet API", "https://www.bankofcanada.ca/terms/",
                       posted=lambda day: day),
    frb.SOURCE: Source(frb.LICENSE_CLASS, "Source: Board of Governors of the Federal Reserve System",
                       "H.15 Selected Interest Rates", frb.TERMS_URL, posted=market_calendar.first_board_day_after),
    ust.SOURCE: Source(ust.LICENSE_CLASS, "Source: U.S. Department of the Treasury",
                       "HQM corporate bond yield curve, monthly average spot rates", ust.PAGE,
                       posted=lambda month: _month_end(month) + timedelta(days=15), ends=_month_end),
}  # fmt: skip


@dataclass(frozen=True)
class MacroLoadReport:
    snapshot_id: str
    series: tuple[str, ...]
    observations_inserted: int
    missing_values: int  # dates in the document with no value for a series
    value_changes: int  # values that differ from an earlier capture of the same date (both kept)


Parsed = tuple[dict[str, dict], list[tuple[str, date, Decimal]], int]  # descriptions, (series, date, value), gaps


def _utc(text: str) -> datetime:
    stamp = datetime.fromisoformat(text)
    if stamp.tzinfo is None:
        raise ValueError(f"retrieval time {text!r} has no time zone")
    return stamp.astimezone(UTC).replace(tzinfo=None)


def available_at(obs_date: date, source: str = boc.SOURCE) -> datetime:
    """The close (naive UTC) of the first NYSE session after the day the observation counts as posted."""
    posted = SOURCES[source].posted(obs_date)
    return market_calendar.close_at(market_calendar.first_session_after(posted)).replace(tzinfo=None)


def _number(text: str, where: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"{where}: value {text!r} is not a number") from None
    if not value.is_finite() or value.as_tuple().exponent < -VALUE_SCALE:
        raise ValueError(f"{where}: value {text!r} is not finite or has more than {VALUE_SCALE} decimals")
    return value


def parse_valet(doc: dict) -> Parsed:
    """(series descriptions, (series, date, value) rows, missing cells) from a Valet observations document."""
    details, observations = doc.get("seriesDetail"), doc.get("observations")
    if not isinstance(details, dict) or not details or not isinstance(observations, list):
        raise ValueError("not a Valet observations document: seriesDetail and observations expected")
    meta = {}
    for series_id, detail in details.items():
        if (detail.get("dimension") or {}).get("key") != "d":
            raise ValueError(f"{series_id}: expected observations keyed by date ('d')")
        metadata = detail.get("metadata") or {}
        meta[series_id] = {"title": detail.get("label") or series_id, "description": detail.get("description"),
                           "units": metadata.get("unit"), "frequency": metadata.get("frequency")}  # fmt: skip
    rows, missing, seen = [], 0, set()
    for obs in observations:
        day = date.fromisoformat(obs["d"])
        if unknown := set(obs) - {"d"} - set(meta):
            raise ValueError(f"{day}: values for series without a description: {sorted(unknown)}")
        for series_id in meta:
            cell = obs.get(series_id)
            text = cell.get("v") if isinstance(cell, dict) else None
            if text is None or text == "":
                missing += 1
                continue
            if (series_id, day) in seen:
                raise ValueError(f"{series_id} {day}: date repeated in one document")
            seen.add((series_id, day))
            rows.append((series_id, day, _number(str(text), f"{series_id} {day}")))
    return meta, rows, missing


H15_FILE = "H15_data.xml"
H15_MAX_BYTES = 500_000_000  # unpacked; 71 MB in December 2026
H15_UNIT = {"UNIT": "Percent:_Per_Year", "UNIT_MULT": "1"}
H15_FREQUENCY = {"B": ("9", "business daily"), "D": ("8", "daily")}  # by the end of the Board's name for the series
H15_NO_VALUE = ("NA", "ND", "NC")  # the Board's codes: not available, no data, not calculable; all with -9999


def _rate(text: str, where: str) -> Decimal:
    """A US rate in percent. A missing-value code or a slip of scale is refused, however it is written."""
    value = _number(text, where)
    if not -10 < value < 100:
        raise ValueError(f"{where}: {text!r} is not a plausible rate in percent")
    return value


def parse_h15(raw: bytes, series: Iterable[Series], start: date) -> Parsed:
    """The planned series, from `start`, out of the Board's H.15 package (a zip with one XML file of every series).

    Each series must be in the file exactly once under the Board's name, with the planned title and a description, in
    percent a year, at the frequency its name gives; its dates follow each other without a gap (every weekday, or every
    day), and each holds a rate or one of the Board's no-value codes. Anything else is refused.
    """
    wanted, found = {s.name: s for s in series}, {}
    rows, missing, due, flags = [], 0, None, []
    current, label, chars = None, "", []

    def opened(tag: str, attrs: dict[str, str]) -> None:
        nonlocal current, missing, due
        tag = tag.rpartition(":")[2]
        if tag == "Obs":
            if current is None:
                return
            day = date.fromisoformat(attrs["TIME_PERIOD"])
            where, status, value = f"{current.id} {day}", attrs["OBS_STATUS"], attrs["OBS_VALUE"]
            weekdays = current.name.endswith(".B")
            if (due is not None and day != due) or (weekdays and day.weekday() > 4):
                raise ValueError(
                    f"{where}: {due or 'a weekday'} expected; the dates of a series must follow each other"
                )
            due = day + timedelta(days=3 if weekdays and day.weekday() == 4 else 1)
            if (value == "-9999") != (status in H15_NO_VALUE) or status not in ("A", *H15_NO_VALUE):
                raise ValueError(f"{where}: status {status!r} with value {value!r}")
            if day < start:
                return
            if status == "A":
                rows.append((current.id, day, _rate(value, where)))
            else:
                missing += 1
        elif tag == "Series":
            current, due = wanted.get(attrs.get("SERIES_NAME", "")), None
            if current is None:
                return
            if current.name in found:
                raise ValueError(f"{current.name}: in the file twice")
            code, words = H15_FREQUENCY[current.name.rpartition(".")[2]]
            if any(attrs.get(k) != v for k, v in H15_UNIT.items()) or attrs.get("FREQ") != code:
                raise ValueError(f"{current.name}: not a {words} series in percent a year: {attrs}")
            found[current.name] = {"units": "Percent", "frequency": words}
        chars.clear()

    def closed(tag: str) -> None:
        nonlocal current, label
        tag, text = tag.rpartition(":")[2], "".join(chars).strip()
        if tag == "Series":
            current = None
        elif tag == "Test":
            flags.append(text)
        elif tag == "AnnotationType":
            label = {"Short Description": "title", "Long Description": "description"}.get(text, "")
        elif tag == "AnnotationText" and current is not None and label:
            found[current.name][label] = " ".join(text.split())
        chars.clear()

    def refuse_doctype(*_: object) -> None:
        raise ValueError("the XML declares a document type")

    parser = expat.ParserCreate()
    parser.StartElementHandler, parser.EndElementHandler = opened, closed
    parser.CharacterDataHandler, parser.StartDoctypeDeclHandler = chars.append, refuse_doctype
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as package:
            members = [m for m in package.infolist() if m.filename == H15_FILE]
            if len(members) != 1:
                raise ValueError(f"not the Board's H.15 package: {len(members)} files named {H15_FILE}")
            if members[0].file_size > H15_MAX_BYTES:
                raise ValueError(f"{H15_FILE} unpacks to more than {H15_MAX_BYTES:,} bytes")
            with package.open(members[0]) as xml:
                parser.ParseFile(xml)
    except (zipfile.BadZipFile, expat.ExpatError, KeyError) as exc:
        raise ValueError(f"not the Board's H.15 package: {type(exc).__name__}: {exc}") from None
    if flags != ["false"]:
        raise ValueError(f"the file must say once that it is not a test; it says {flags}")
    for name, s in wanted.items():
        if name not in found:
            raise ValueError(f"{s.id}: the file has no series {name}")
        if found[name].get("title") != s.title:
            raise ValueError(f"{s.id}: the Board titles {name} {found[name].get('title')!r}, the plan {s.title!r}")
        if not found[name].get("description"):
            raise ValueError(f"{s.id}: the file does not describe {name}")
        if not any(r[0] == s.id for r in rows):
            raise ValueError(f"{s.id}: {name} has no value since {start}")
    return {s.id: found[name] for name, s in wanted.items()}, rows, missing


HQM_TITLE = ("The Treasury High Quality Market (HQM) Corporate Bond Yield Curve", "Monthly Average Spot Rates, Percent")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
HQM_FIRST_ROW, HQM_FIRST_COLUMN = 6, 2  # maturity 0.5; January of the first year


def parse_hqm(raw: bytes, series: Iterable[Series], years: tuple[int, ...]) -> Parsed:
    """The planned maturities out of one of Treasury's monthly average HQM spot-rate files (an old `.xls`).

    The layout is checked in full: the two title lines, a column per month of the `years` in the file's name, a row per
    half year of maturity from 0.5 to 100. A month is stored under its first day. The months still to come are blank
    at the end of the row; a blank before a value, or a cell that is not a number, is refused.
    """
    try:
        book = xlrd.open_workbook(file_contents=raw, logfile=io.StringIO())
    except Exception as exc:  # a damaged file makes xlrd raise many kinds of error
        raise ValueError(f"not a readable .xls file: {type(exc).__name__}: {exc}") from None
    if book.nsheets != 1:
        raise ValueError(f"expected one sheet, found {book.nsheets}")
    sheet = book.sheet_by_index(0)
    grid = [sheet.row_values(r) for r in range(sheet.nrows)]
    maturities = [n / 2 for n in range(1, 201)]
    if tuple(row[0] for row in grid[:2]) != HQM_TITLE or [row[0] for row in grid[HQM_FIRST_ROW:]] != maturities:
        raise ValueError("not Treasury's monthly average HQM spot-rate file: other titles or maturities")
    columns = [date(year, month, 1) for year in years for month in range(1, 13)]
    if grid[3][HQM_FIRST_COLUMN:] != [str(c.year) if c.month == 1 else "" for c in columns]:
        raise ValueError(f"the year headings are not {years[0]} to {years[-1]}, as the file's name says")
    if grid[4][HQM_FIRST_COLUMN:] != [MONTHS[c.month - 1] for c in columns]:
        raise ValueError("unexpected month headings")
    meta, rows = {}, []
    for s in series:
        row, ended = HQM_FIRST_ROW + maturities.index(s.maturity), False
        for column, month in enumerate(columns, HQM_FIRST_COLUMN):
            kind, where = sheet.cell_type(row, column), f"{s.id} {month:%Y-%m}"
            if kind in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                ended = True
                continue
            if ended or kind != xlrd.XL_CELL_NUMBER:
                raise ValueError(f"{where}: {'a value after a blank month' if ended else 'not a number'}")
            rows.append((s.id, month, _rate(repr(grid[row][column]), where)))
        if not any(r[0] == s.id for r in rows):
            raise ValueError(f"{s.id}: no value for maturity {s.maturity}")
        meta[s.id] = {"title": f"HQM corporate bond spot rate, {s.maturity} years", "units": "Percent",
                      "description": ". ".join(HQM_TITLE), "frequency": "monthly average"}  # fmt: skip
    return meta, rows, 0


def _allowed(parsed: Parsed, allowed: Iterable[str]) -> Parsed:
    if refused := sorted(set(parsed[0]) - set(allowed)):
        raise ValueError(f"series not on the allowlist (configs/ingest.toml [boc]): {refused}")
    return parsed


def load_valet(
    con: duckdb.DuckDBPyConnection, path: str | Path, *, allowed: Iterable[str], url: str = "", retrieved_at: str = ""
) -> MacroLoadReport:
    """Load one Bank of Canada Valet snapshot; refuses series not on the allowlist (see `_load`)."""
    return _load(con, path, boc.SOURCE, lambda raw: _allowed(parse_valet(json.loads(raw)), allowed), url,
                 retrieved_at)  # fmt: skip


def _planned(series: Iterable[Series], source: str) -> tuple[Series, ...]:
    if planned := tuple(series):
        return planned
    raise ValueError(f"the download plan names no {source} series, so nothing would load")


def load_h15(
    con: duckdb.DuckDBPyConnection, path: str | Path, *, series: Iterable[Series], start: date, url: str = "",
    retrieved_at: str = "",
) -> MacroLoadReport:  # fmt: skip
    """Load the planned series of one H.15 snapshot (see `_load`)."""
    series = _planned(series, frb.SOURCE)
    return _load(con, path, frb.SOURCE, lambda raw: parse_h15(raw, series, start), url, retrieved_at)


def load_hqm(
    con: duckdb.DuckDBPyConnection, path: str | Path, *, series: Iterable[Series], url: str = "",
    retrieved_at: str = "",
) -> MacroLoadReport:  # fmt: skip
    """Load the planned maturities of one HQM snapshot, under Treasury's own file name (see `_load`)."""
    series, years = _planned(series, ust.SOURCE), ust.years(Path(path).name)
    return _load(con, path, ust.SOURCE, lambda raw: parse_hqm(raw, series, years), url, retrieved_at)


def _load(
    con: duckdb.DuckDBPyConnection, path: str | Path, source: str, parse: Callable[[bytes], Parsed], url: str,
    retrieved_at: str,
) -> MacroLoadReport:  # fmt: skip
    """Load one snapshot in a single transaction. Re-loading the same bytes adds only what they have not given yet:
    nothing, unless the plan now asks for another of the file's series or for earlier dates.

    Refuses files without a retrieval time (a value's first capture is half of its point-in-time availability),
    observations of a day or month not over at the capture, and a series already stored from another source.
    """
    raw = Path(path).read_bytes()
    snapshot_id = hashlib.sha256(raw).hexdigest()
    known = con.execute("SELECT 1 FROM source_snapshot WHERE snapshot_id = ?", [snapshot_id]).fetchone()
    if not retrieved_at:
        raise ValueError(f"{Path(path).name}: retrieval time unknown; load it from a snapshot folder with its "
                         "MANIFEST.json")  # fmt: skip
    captured, about = _utc(retrieved_at), SOURCES[source]
    meta, rows, missing = parse(raw)
    if known:
        given = set(con.execute("SELECT series_id, obs_date FROM macro_obs WHERE snapshot_id = ?",
                                [snapshot_id]).fetchall())  # fmt: skip
        rows = [r for r in rows if (r[0], r[1]) not in given]
        meta = {s: m for s, m in meta.items() if s in {r[0] for r in rows}}
        if not rows:
            return MacroLoadReport(snapshot_id, (), 0, 0, 0)
    if late := [f"{s} {d}" for s, d, _ in rows if about.ends(d) > captured.date()]:
        raise ValueError(f"observations dated after the capture ({retrieved_at}): {late[:3]}")
    stored: dict[tuple[str, date], list[tuple[Decimal, str]]] = {}
    marks = ",".join("?" * len(meta))
    for series_id, other in con.execute(
        f"SELECT series_id, source FROM macro_series WHERE series_id IN ({marks})", list(meta)
    ).fetchall():
        if other != source:
            raise ValueError(f"{series_id} is already stored from {other}, not {source}; rebuild the database")
    for series_id, day, value, snap in con.execute(
        f"SELECT series_id, obs_date, value, snapshot_id FROM macro_obs WHERE series_id IN ({marks})", list(meta)
    ).fetchall():
        stored.setdefault((series_id, day), []).append((value, snap))
    exceptions = []
    for series_id, day, value in rows:
        earlier = [(v, s) for v, s in stored.get((series_id, day), []) if v != value]
        if earlier:
            old, old_snapshot = earlier[0]
            detail = (f"{source} {series_id} {day}: snapshot {snapshot_id[:12]} has {value}; "
                      f"earlier {old_snapshot[:12]} had {old}")  # fmt: skip
            exception_id = hashlib.sha256(f"macro|{series_id}|{day}|{snapshot_id}".encode()).hexdigest()[:32]
            exceptions.append((exception_id, 0, series_id, day, None, "macro_value_change", detail))
    frame = pd.DataFrame(
        [(s, d, str(v), available_at(d, source), captured, snapshot_id) for s, d, v in rows],
        columns=["series_id", "obs_date", "value", "available_at", "retrieved_at", "snapshot_id"],
    )
    series_rows = [(s, source, m["title"], m["description"], m["units"], m["frequency"], about.license_class,
                    about.attribution, about.terms_url, snapshot_id) for s, m in meta.items()]  # fmt: skip
    con.begin()
    try:
        con.execute(
            "INSERT OR IGNORE INTO source_snapshot VALUES (?, ?, ?, ?, ?, ?, ?)",
            [snapshot_id, source, url, retrieved_at, len(raw), str(path), about.license_class],
        )
        con.executemany("INSERT OR IGNORE INTO macro_series VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", series_rows)
        if exceptions:
            con.executemany("INSERT OR IGNORE INTO data_exception VALUES (?, ?, ?, ?, ?, ?, ?, 'open')", exceptions)
        con.register("new_macro_obs", frame)
        con.execute(
            """INSERT INTO macro_obs SELECT series_id, CAST(obs_date AS DATE), CAST(value AS DECIMAL(38, 6)),
                   available_at, retrieved_at, snapshot_id FROM new_macro_obs"""
        )
        con.unregister("new_macro_obs")
        con.commit()
    except Exception:
        con.rollback()
        raise
    return MacroLoadReport(snapshot_id, tuple(meta), len(rows), missing, len(exceptions))


def values_as_of(
    con: duckdb.DuckDBPyConnection, as_of: date | None = None, series: Iterable[str] | None = None
) -> pd.DataFrame:
    """Every observation usable at the close of `as_of`, one version per series and date (see the module doc).

    Without `as_of`, the newest capture of every observation, with status `latest`. A database file written before
    the rate tables existed simply has no rows.
    """
    cutoff = None if as_of is None else market_calendar.cutoff_at(as_of).replace(tzinfo=None)
    where, params = [], []
    if cutoff is not None:
        where.append("o.available_at <= ?")
        params.append(cutoff)
    if series := list(series or []):
        where.append(f"o.series_id IN ({','.join('?' * len(series))})")
        params += series
    sql = """SELECT o.series_id, s.title, s.units, o.obs_date, o.value, o.available_at, o.retrieved_at, o.snapshot_id,
                    s.source
             FROM macro_obs o JOIN macro_series s USING (series_id)"""
    try:
        fetched = con.execute(sql + (" WHERE " + " AND ".join(where) if where else ""), params).fetchall()
    except duckdb.CatalogException:
        fetched = []
    best: dict[tuple[str, date], tuple] = {}
    for row in fetched:
        known = cutoff is None or row[6] <= cutoff
        seconds = (row[6] - _EPOCH).total_seconds()
        rank = (known, seconds if known else -seconds, row[7])  # latest known capture, else the earliest one
        if (row[0], row[3]) not in best or rank > best[(row[0], row[3])][0]:
            best[(row[0], row[3])] = (rank, row, known)
    status = {True: "point_in_time", False: "reconstructed"}
    out = [[*row, "latest" if cutoff is None else status[known]] for _, row, known in best.values()]
    frame = pd.DataFrame(out, columns=VALUE_COLUMNS)
    return frame.sort_values(["series_id", "obs_date"], ignore_index=True)


def latest_values(
    con: duckdb.DuckDBPyConnection, as_of: date | None = None, series: Iterable[str] | None = None
) -> pd.DataFrame:
    """Per series, the last observation usable at the close of `as_of` (or the newest one)."""
    return values_as_of(con, as_of, series).groupby("series_id").tail(1).reset_index(drop=True)
