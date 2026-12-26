"""SEC's Financial Statement Data Sets, read for the universe's preliminary ranking (D-132, Codex HHH6).

Each quarter's zip holds the as-filed statement data of every 10-K and 10-Q accepted in that quarter: `sub.txt`, one
row per filing (EDGAR's SIC and business address at filing, the acceptance time), and `num.txt`, one row per value
(tag, taxonomy version, period end rounded to a month end, number of quarters, unit, axis members, co-registrant).
Both are UTF-8, tab-delimited, with a lower-case header row; a field that holds a tab is wrapped in double quotes
(162 rows of the 2025-2026 files, all in the axis-member column). Only these two files are read, row by row from
the verified zip, so nothing is extracted to disk.

A candidate's FY2025 revenue is a consolidated (no axis member, no co-registrant), four-quarter USD value of one of
the three revenue concepts in the standard us-gaap taxonomy, for a period ending in 2025, from any 10-K in the data
sets: the first concept in order of precedence that has one, then the latest accepted filing (a later 10-K's
comparative may restate it, HHH1). Its name, SIC and address are those of its latest 10-K in the data sets.
"""

from __future__ import annotations

import csv
import io
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from aegis.ingest import sec
from aegis.universe import rank
from aegis.xbrl import archive

QUARTERS = ("2025q1", "2025q2", "2025q3", "2025q4", "2026q1", "2026q2", "2026q3")  # 2026q4 is not published yet
FORMS = frozenset({"10-K"})
READ = ("sub.txt", "num.txt")
MAX_ENTRY_BYTES = 4_000_000_000
SUB_COLUMNS = ("adsh", "cik", "name", "sic", "countryba", "stprba", "form", "period", "filed", "accepted")
NUM_COLUMNS = ("adsh", "tag", "version", "ddate", "qtrs", "uom", "segments", "coreg", "value")


@dataclass(frozen=True)
class Filing:
    adsh: str
    cik: int
    name: str
    sic: int | None
    country: str
    state: str
    filed: date
    accepted: str  # "yyyy-mm-dd hh:mm:ss" as the data sets give it; compared only with other data-set times


@dataclass(frozen=True)
class Fact:
    adsh: str
    tag: str
    year_end: date
    value: int


def quarter_files(folder: Path) -> list[Path]:
    """The data-set zips of a snapshot's `fsds` folder, one per quarter in QUARTERS; all must be there."""
    paths = [folder / sec.file_name(sec.fsds_url(q)) for q in QUARTERS]
    if missing := [p.name for p in paths if not p.is_file()]:
        raise ValueError(f"{folder}: data sets missing: {', '.join(missing)}")
    return paths


class _Bounded(io.RawIOBase):
    """A zip entry's stream that refuses to yield more than `limit` bytes, whatever the zip header says."""

    def __init__(self, raw: io.BufferedIOBase, name: str, limit: int) -> None:
        self.raw, self.name, self.left = raw, name, limit

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray | memoryview) -> int:
        n = self.raw.readinto(buffer)
        self.left -= n
        if self.left < 0:
            raise archive.ArchiveRefused(f"{self.name}: larger than the reader allows")
        return n


def _lines(zf: zipfile.ZipFile, name: str, needed: tuple[str, ...]) -> Iterator[tuple[int, dict[str, str]]]:
    """(line number, {column: text}) for each row of one tab-delimited file, quoted fields read whole."""
    with zf.open(name) as raw:
        text = io.TextIOWrapper(io.BufferedReader(_Bounded(raw, name, MAX_ENTRY_BYTES)), encoding="utf-8", newline="")
        reader = csv.reader(text, delimiter="\t", quotechar='"', strict=True)
        try:
            header = next(reader, [])
            if missing := [c for c in needed if c not in header]:
                raise archive.ArchiveRefused(f"{name}: columns missing: {', '.join(missing)}")
            at = {c: header.index(c) for c in needed}
            for parts in reader:
                if len(parts) != len(header):
                    raise archive.ArchiveRefused(
                        f"{name} line {reader.line_num}: {len(parts)} fields, the header has {len(header)}"
                    )
                yield reader.line_num, {c: parts[i] for c, i in at.items()}
        except (csv.Error, UnicodeDecodeError) as exc:
            raise archive.ArchiveRefused(f"{name} line {reader.line_num}: {exc}") from exc


def _day(text: str) -> date:
    return date(int(text[:4]), int(text[4:6]), int(text[6:8]))


def read_quarter(path: Path) -> tuple[list[Filing], list[Fact]]:
    """The 10-K filings in one quarter's zip, and their FY2025 revenue values."""
    with zipfile.ZipFile(io.BytesIO(archive.verified_bytes(path))) as zf:
        names = {i.filename for i in zf.infolist()}
        if missing := [n for n in READ if n not in names]:
            raise archive.ArchiveRefused(f"{path.name}: {', '.join(missing)} missing")
        tenks: dict[str, Filing] = {}
        for n, r in _lines(zf, "sub.txt", SUB_COLUMNS):
            if r["form"] not in FORMS:
                continue
            try:
                tenks[r["adsh"]] = Filing(r["adsh"], int(r["cik"]), r["name"], int(r["sic"]) if r["sic"] else None,
                                          r["countryba"], r["stprba"], _day(r["filed"]), r["accepted"])  # fmt: skip
            except ValueError as exc:
                raise archive.ArchiveRefused(f"{path.name} sub.txt line {n}: {exc}") from exc
        facts = []
        for n, r in _lines(zf, "num.txt", NUM_COLUMNS):
            if (r["adsh"] not in tenks or r["tag"] not in rank.CONCEPTS or not r["version"].startswith("us-gaap/")
                    or r["qtrs"] != "4" or r["uom"] != "USD" or r["segments"] or r["coreg"] or not r["value"]
                    or r["ddate"][:4] != str(rank.REVENUE_YEAR)):  # fmt: skip
                continue
            try:
                facts.append(Fact(r["adsh"], r["tag"], _day(r["ddate"]), int(Decimal(r["value"]).to_integral_value())))
            except (ValueError, InvalidOperation) as exc:
                raise archive.ArchiveRefused(f"{path.name} num.txt line {n}: {exc}") from exc
    return list(tenks.values()), facts


def candidates(quarters: list[tuple[list[Filing], list[Fact]]]) -> list[rank.Candidate]:
    """Every 10-K filer in the data sets, screened by the as-filed checks, with its FY2025 revenue (HHH1)."""
    filings = {f.adsh: f for fs, _ in quarters for f in fs if rank.usable(None, f.filed)}
    latest: dict[int, Filing] = {}
    for f in filings.values():
        if f.cik not in latest or (f.accepted, f.adsh) > (latest[f.cik].accepted, latest[f.cik].adsh):
            latest[f.cik] = f
    best: dict[int, tuple[tuple, rank.Revenue]] = {}
    for _, facts in quarters:
        for x in facts:
            if (f := filings.get(x.adsh)) is None:
                continue
            key = (-rank.CONCEPTS.index(x.tag), f.accepted, x.adsh, x.year_end, x.value)
            if f.cik not in best or key > best[f.cik][0]:
                best[f.cik] = (key, rank.Revenue(x.tag, x.value, x.year_end, x.adsh, f.filed))
    return [rank.screen(cik, f.name, f.sic, f.country, f.state, best[cik][1] if cik in best else None)
            for cik, f in sorted(latest.items())]  # fmt: skip


def load(folder: Path) -> list[rank.Candidate]:
    return candidates([read_quarter(p) for p in quarter_files(folder)])
