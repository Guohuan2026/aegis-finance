"""The universe's verification pool (D-131 GGG5, D-132 HHH6) and its download guard.

The preliminary order is the frozen ranking rule applied to every 10-K filer in SEC's as-filed data sets (`fsds.py`),
continued past 70 with the same one-third cap. Candidates are verified in that order, in blocks of 50: a block is
written to `data/curated/universe_pool.csv` as pending, with a download plan for its submissions indexes; once
Guohuan approves the block, `aegis ingest` may fetch them (the guard reads the file, as it reads the peer list,
D-103). The final ranking is the same rule over the candidates still eligible after verification; a candidate not
verified yet holds its place. The next block is added only while the first 70 places hold an unverified candidate,
so the data sets alone, all filed before the cutoff, decide how far the pool goes. Design v2 (D-221) does the same for
170 places, adding at once every block that a listed place needs.
"""

from __future__ import annotations

import csv
import dataclasses
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from aegis.ingest import sec
from aegis.ingest.plan import IngestPlan
from aegis.universe import rank
from aegis.valuation import peers as valuation_peers

POOL = Path("data/curated/universe_pool.csv")
FIELDS = ("block", "prelim_rank", "cik", "entity_name", "sic_group", "revenue", "accession", "status", "approved_by",
          "approved_on")  # fmt: skip
PENDING, APPROVED = "pending", "approved"
BLOCK = 50


@dataclass(frozen=True)
class PoolRow:
    block: int
    prelim_rank: int
    cik: int
    entity_name: str
    sic_group: str
    revenue: int
    accession: str
    status: str = PENDING
    approved_by: str = ""
    approved_on: str = ""


def prelim_order(candidates: list[rank.Candidate]) -> list[rank.Ranked]:
    """The ranking rule over the as-filed candidates, continued past 70 for verification."""
    return rank.rank(candidates, total=sum(not c.excluded for c in candidates))


def read_pool(path: Path = POOL) -> list[PoolRow]:
    if not path.exists():
        return []
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(FIELDS)}")
        rows = []
        for n, r in enumerate(reader, start=2):
            try:
                ints = {k: int(r[k]) for k in ("block", "prelim_rank", "cik", "revenue")}
                row = PoolRow(**ints, **{k: r[k] for k in FIELDS if k not in ints})
                if row.approved_on:
                    date.fromisoformat(row.approved_on)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{path} line {n}: {exc}") from exc
            if row.status not in (PENDING, APPROVED):
                raise ValueError(f"{path} line {n}: status must be {PENDING} or {APPROVED}")
            if row.status == APPROVED and not (row.approved_by and row.approved_on):
                raise ValueError(f"{path} line {n}: an approved row needs approved_by and approved_on")
            rows.append(row)
    if [r.prelim_rank for r in rows] != list(range(1, len(rows) + 1)):
        raise ValueError(f"{path}: prelim_rank must run 1, 2, 3, ... in order")
    if any(r.block != (r.prelim_rank - 1) // BLOCK + 1 for r in rows):
        raise ValueError(f"{path}: block must be the preliminary rank's block of {BLOCK}")
    if len({r.cik for r in rows}) != len(rows):
        raise ValueError(f"{path}: a CIK appears twice")
    return rows


def write_pool(rows: list[PoolRow], path: Path = POOL) -> None:
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(FIELDS)
        for r in rows:
            w.writerow(dataclasses.astuple(r))


def add_block(order: list[rank.Ranked], rows: list[PoolRow]) -> list[PoolRow]:
    """The pool with its next block of 50 from the preliminary order added, pending; the existing rows must match."""
    for r in rows:
        if r.prelim_rank > len(order) or order[r.prelim_rank - 1].candidate.cik != r.cik:
            raise ValueError(f"the pool's rank {r.prelim_rank} (CIK {r.cik}) does not match the data sets' order; "
                             "the data sets changed since the pool was written")  # fmt: skip
    start = len(rows)
    block = start // BLOCK + 1
    new = []
    for i, ranked in enumerate(order[start : start + BLOCK]):
        c = ranked.candidate
        new.append(PoolRow(block, start + i + 1, c.cik, " ".join(c.name.split()), c.group, c.revenue.value,
                           c.revenue.accn))  # fmt: skip
    if not new:
        raise ValueError("no candidates left in the preliminary order")
    return rows + new


def add_needed_blocks(order: list[rank.Ranked], rows: list[PoolRow], listed: list[rank.Ranked]) -> list[PoolRow]:
    """The pool with every block that a listed place still outside it needs (design v2; D-221)."""
    wanted = {r.candidate.cik for r in listed} - {r.cik for r in rows}
    while wanted:
        rows = add_block(order, rows)
        wanted -= {r.cik for r in rows}
    return rows


_HEAD = (
    "# Written by `aegis universe pool` (M4 increment 3; D-131, D-132). `aegis ingest` refuses it until Guohuan\n"
    "# approves these companies in data/curated/universe_pool.csv. The SEC User-Agent is read from SEC_USER_AGENT\n"
    '# at run time and never written to disk.\n\nraw_root = "data/raw"\nmanifest_root = "data/manifests"\n'
)


def _company(cik: int, name: str, extra: str) -> str:
    return f'\n[[sec.company]]\ncik = {cik}\nticker = "CIK{cik}"  # {" ".join(name.split())[:60]}\n{extra}'


def plan_text(rows: list[PoolRow], block: int) -> str:
    """The download plan for one block: each candidate's submissions index, in a folder named CIK<n>."""
    chosen = [r for r in rows if r.block == block]
    head = (f"# Universe pool block {block}: the submissions indexes of the candidates ranked "
            f"{chosen[0].prelim_rank}-{chosen[-1].prelim_rank} in the preliminary order.\n")  # fmt: skip
    body = "".join(_company(r.cik, r.entity_name, "companyfacts = false\nsubmissions = true\n") for r in chosen)
    return head + _HEAD + body


def pages_text(block: int, needed: dict[int, tuple[str, list[str]]]) -> str:
    """The download plan for older submissions pages that verification needs: {cik: (name, page names)}."""
    head = f"# Universe pool block {block}: older submissions pages needed before a candidate may be excluded.\n"
    body = "".join(_company(cik, name, "submission_pages = [" + ", ".join(f'"{p}"' for p in pages) + "]\n")
                   for cik, (name, pages) in sorted(needed.items()))  # fmt: skip
    return head + _HEAD + body


def require_approved(plan: IngestPlan, peers: Path = valuation_peers.PEERS, pool: Path = POOL) -> None:
    """Before a live SEC download: every company but Hershey is an approved pool candidate or an approved peer."""
    approved = {r.cik for r in read_pool(pool) if r.status == APPROVED}
    rest = tuple(c for c in plan.companies if c.cik not in approved)
    try:
        valuation_peers.require_approved(dataclasses.replace(plan, companies=rest), peers)
    except ValueError as exc:
        names = ", ".join(c.ticker for c in rest if c.cik != valuation_peers.SUBJECT)
        raise ValueError(f"{exc}; not an approved universe candidate in {pool} either (D-132): {names}") from exc


def load_json(path: Path) -> dict:
    """A raw snapshot file, after its bytes are matched to the MANIFEST.json beside it."""
    from aegis.xbrl import archive

    return json.loads(archive.verified_bytes(path))


def _snapshot_key(folder: Path) -> tuple[date, int]:
    """Snapshot folders are <date> or <date>-<n> (a same-day refresh); later sorts higher."""
    day, n = folder.name[:10], folder.name[11:]
    return date.fromisoformat(day), int(n or 1)


def _newest(raw_sec: Path, name: str) -> Path | None:
    paths = list(raw_sec.glob(f"*/*/{name}"))
    return max(paths, key=lambda p: (_snapshot_key(p.parent.parent), p.parent.name)) if paths else None


def submissions_of(raw_sec: Path, cik: int) -> tuple[dict | None, dict[str, dict]]:
    """A CIK's newest submissions index and every older page downloaded so far, verified against their manifests."""
    main = _newest(raw_sec, sec.file_name(sec.submissions_url(cik)))
    if main is None:
        return None, {}
    submissions = load_json(main)
    pages = {}
    for page in rank.older_pages(submissions):
        if (path := _newest(raw_sec, sec.file_name(sec.submissions_page_url(page)))) is not None:
            pages[page] = load_json(path)
    return submissions, pages


def verified(rows: list[PoolRow], candidates: list[rank.Candidate], raw_sec: Path) -> dict[int, rank.Candidate]:
    """Each pool candidate checked against its downloaded submissions (pending while not downloaded)."""
    by_cik = {c.cik: c for c in candidates}
    out = {}
    for r in rows:
        if r.cik not in by_cik:
            raise ValueError(f"pool CIK {r.cik} is not a candidate in the data sets")
        out[r.cik] = rank.verify(by_cik[r.cik], *submissions_of(raw_sec, r.cik))
    return out


def final(candidates: list[rank.Candidate], checked: dict[int, rank.Candidate],
          total: int = rank.TOTAL) -> list[rank.Ranked]:  # fmt: skip
    """The ranking after verification: verified candidates replace their as-filed selves; the rest hold places."""
    return rank.rank([checked.get(c.cik, c) for c in candidates], total)


def complete(ranked: list[rank.Ranked]) -> bool:
    return bool(ranked) and not any(r.candidate.pending for r in ranked)
