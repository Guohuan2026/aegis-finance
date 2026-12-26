"""The download plan (configs/ingest.toml), validated in full before any request is made (D-029, D-236)."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from aegis.ingest import boc, frb, sec, ust
from aegis.ingest.snapshot import Planned

SOURCES = ("sec", "boc", "frb", "ust")
TICKER = re.compile(r"[A-Z][A-Z0-9.\-]{0,12}")  # a ticker, or CIK<number> for a universe candidate
QUARTER = re.compile(r"20\d\dq[1-4]")  # a Financial Statement Data Sets quarter, e.g. 2025q1
SERIES_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._]{0,63}")
US_SERIES_ID = re.compile(r"[A-Z0-9][A-Z0-9_]{0,63}")  # our id for a US rate, e.g. DGS10
H15_NAME = re.compile(r"[A-Z0-9_]{1,40}\.[BD]")  # the Board's name for it, RIFLGFCY10_N.B; .B and .D are the daily ones
ROLE = re.compile(r"[a-z][a-z0-9_]{0,63}")


@dataclass(frozen=True)
class Company:
    cik: int
    ticker: str
    companyfacts: bool
    submissions: bool
    documents: tuple[str, ...]
    submission_pages: tuple[str, ...] = ()  # older submissions index pages (D-132)


@dataclass(frozen=True)
class Series:
    id: str
    role: str
    name: str = ""  # H.15: the Board's series name, and
    title: str = ""  # its short description, which must match the file's
    maturity: float = 0.0  # HQM: the maturity in years


@dataclass(frozen=True)
class IngestPlan:
    raw_root: Path
    manifest_root: Path
    companies: tuple[Company, ...]
    boc_start: date | None
    series: tuple[Series, ...]
    frb_start: date | None = None
    frb_series: tuple[Series, ...] = ()
    ust_files: tuple[str, ...] = ()
    ust_series: tuple[Series, ...] = ()
    fsds: tuple[str, ...] = ()  # SEC Financial Statement Data Sets quarters (D-132)

    @property
    def series_ids(self) -> frozenset[str]:
        """The Bank of Canada allowlist: only these series are fetched or loaded."""
        return frozenset(s.id for s in self.series)

    def items(self, source: str) -> dict[str, list[Planned]]:
        """{group folder: files} for one source."""
        if source == "sec":
            groups = {c.ticker.lower(): sec.plan(c.cik, c.ticker, companyfacts=c.companyfacts,
                                                 submissions=c.submissions, documents=c.documents,
                                                 submission_pages=c.submission_pages)
                      for c in self.companies}  # fmt: skip
            if self.fsds:
                groups[sec.FSDS_GROUP] = sec.fsds_plan(self.fsds)
            return groups
        if source == "boc":
            return {boc.GROUP: [boc.planned(s.id, self.boc_start) for s in self.series]} if self.series else {}
        if source == "frb":
            return {frb.GROUP: [frb.planned()]} if self.frb_series else {}
        if source == "ust":
            return {ust.GROUP: [ust.planned(name) for name in self.ust_files]} if self.ust_files else {}
        raise ValueError(f"unknown source {source!r}; expected one of {SOURCES}")


def _keys(table: dict, allowed: set[str], where: str) -> None:
    if unknown := set(table) - allowed:
        raise ValueError(f"{where}: unknown keys {sorted(unknown)}")


def _company(raw: dict, n: int) -> Company:
    where = f"sec.company[{n}]"
    _keys(raw, {"cik", "ticker", "companyfacts", "submissions", "documents", "submission_pages"}, where)
    cik, ticker = raw.get("cik"), raw.get("ticker", "")
    if not isinstance(cik, int) or isinstance(cik, bool) or not 0 < cik < 10**10:
        raise ValueError(f"{where}: cik must be a positive integer")
    if not isinstance(ticker, str) or not TICKER.fullmatch(ticker):
        raise ValueError(f"{where}: ticker must start with an upper-case letter, then letters, digits, '.' or '-'")
    flags = {k: raw.get(k, False) for k in ("companyfacts", "submissions")}
    if not all(isinstance(v, bool) for v in flags.values()):
        raise ValueError(f"{where}: companyfacts and submissions must be true or false")
    document = re.compile(rf"Archives/edgar/data/{cik}/\d{{18}}/[A-Za-z0-9][A-Za-z0-9._\-]*")
    documents = raw.get("documents", [])
    if not isinstance(documents, list) or not all(isinstance(d, str) and document.fullmatch(d) for d in documents):
        raise ValueError(f"{where}: documents must be paths like Archives/edgar/data/{cik}/<18-digit accession>/<file>")
    if len(set(documents)) != len(documents):
        raise ValueError(f"{where}: duplicate documents")
    page = re.compile(rf"CIK{cik:010d}-submissions-\d{{3}}\.json")
    pages = raw.get("submission_pages", [])
    if not isinstance(pages, list) or not all(isinstance(p, str) and page.fullmatch(p) for p in pages):
        raise ValueError(f"{where}: submission_pages must be names like CIK{cik:010d}-submissions-001.json")
    if len(set(pages)) != len(pages):
        raise ValueError(f"{where}: duplicate submission_pages")
    return Company(cik, ticker, flags["companyfacts"], flags["submissions"], tuple(documents), tuple(pages))


def _series(raw: dict, n: int, source: str = "boc") -> Series:
    where = f"{source}.series[{n}]"
    _keys(raw, {"id", "role"} | {"frb": {"name", "title"}, "ust": {"maturity"}}.get(source, set()), where)
    series_id, role = raw.get("id", ""), raw.get("role", "")
    pattern, example = (SERIES_ID, "a Valet series name such as V39079") if source == "boc" else (
        US_SERIES_ID, "an upper-case id such as DGS10")  # fmt: skip
    if not isinstance(series_id, str) or not pattern.fullmatch(series_id):
        raise ValueError(f"{where}: id must be {example}")
    if not isinstance(role, str) or not ROLE.fullmatch(role):
        raise ValueError(f"{where}: role must be lower_snake_case")
    name, title, maturity = raw.get("name", ""), raw.get("title", ""), raw.get("maturity", 0.0)
    if source == "frb" and not (isinstance(name, str) and H15_NAME.fullmatch(name)):
        raise ValueError(f"{where}: name must be the Board's for a daily H.15 series, such as RIFLGFCY10_N.B")
    if source == "frb" and not (isinstance(title, str) and title.strip()):
        raise ValueError(f"{where}: title must be the Board's short description of {name}")
    if source == "ust" and not (isinstance(maturity, float) and 0.5 <= maturity <= 100 and maturity * 2 % 1 == 0):
        raise ValueError(f"{where}: maturity must be a number of years from 0.5 to 100.0 in steps of 0.5")
    return Series(series_id, role, name, title, maturity)


def load(path: str | Path) -> IngestPlan:
    with open(path, "rb") as fh:
        raw = tomllib.load(fh)
    _keys(raw, {"raw_root", "manifest_root", *SOURCES}, str(path))
    sec_table, boc_table, frb_table, ust_table = (raw.get(s, {}) for s in SOURCES)
    _keys(sec_table, {"company", "fsds"}, "sec")
    fsds = sec_table.get("fsds", [])
    if not isinstance(fsds, list) or not all(isinstance(q, str) and QUARTER.fullmatch(q) for q in fsds):
        raise ValueError("sec.fsds: each must be a quarter like 2025q1")
    if len(set(fsds)) != len(fsds):
        raise ValueError("duplicate sec.fsds quarters")
    _keys(boc_table, {"start_date", "series"}, "boc")
    _keys(frb_table, {"start_date", "series"}, "frb")
    _keys(ust_table, {"files", "series"}, "ust")
    companies = tuple(_company(c, n) for n, c in enumerate(sec_table.get("company", [])))
    series = tuple(_series(s, n) for n, s in enumerate(boc_table.get("series", [])))
    frb_series = tuple(_series(s, n, "frb") for n, s in enumerate(frb_table.get("series", [])))
    ust_series = tuple(_series(s, n, "ust") for n, s in enumerate(ust_table.get("series", [])))
    files = ust_table.get("files", [])
    if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
        raise ValueError("ust.files: expected a list of file names")
    for name in files:
        ust.years(name)  # refuses any name but a monthly average HQM spot-rate file's
    if bool(files) != bool(ust_series):
        raise ValueError("ust.files and ust.series need each other: the files hold the curve, the series its points")
    if any(c.ticker.lower() == sec.FSDS_GROUP for c in companies):
        raise ValueError(f"sec.company: ticker {sec.FSDS_GROUP.upper()!r} is reserved for the data sets")
    for name, values in (("sec.company tickers", [c.ticker for c in companies]),
                         ("sec.company ciks", [c.cik for c in companies]),
                         ("boc.series ids", [s.id for s in series]),
                         ("ust.files", files),
                         ("series ids", [s.id for s in (*series, *frb_series, *ust_series)]),
                         ("series roles", [s.role for s in (*series, *frb_series, *ust_series)]),
                         ("frb.series names", [s.name for s in frb_series]),
                         ("ust.series maturities", [s.maturity for s in ust_series])):  # fmt: skip
        if len(set(values)) != len(values):
            raise ValueError(f"duplicate {name}")
    frb_start = _date(frb_table.get("start_date"), "frb.start_date")
    if frb_series and frb_start is None:
        raise ValueError("frb.start_date is required: the H.15 file reaches back decades, and only later dates load")
    return IngestPlan(Path(raw.get("raw_root", "data/raw")), Path(raw.get("manifest_root", "data/manifests")),
                      companies, _date(boc_table.get("start_date"), "boc.start_date"), series, frb_start,
                      frb_series, tuple(files), ust_series, tuple(fsds))  # fmt: skip


def _date(value: object, where: str) -> date | None:
    if value is None or isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ValueError(f"{where}: expected YYYY-MM-DD, got {value!r}") from None
