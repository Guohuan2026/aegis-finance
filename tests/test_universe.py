"""The universe selection rule, data-set reader, verification pool and download guard (D-131, D-132), on
synthetic data only: no SEC file is read."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import zipfile
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from aegis import cli
from aegis.ingest import plan as ingest_plan
from aegis.ingest import sec, snapshot
from aegis.qa import gate as qa_gate
from aegis.universe import admit, filings, fsds, pool, rank
from aegis.xbrl import archive

SUB_HEADER = ["adsh", "cik", "name", "sic", "countryba", "stprba", "cityba", "form", "period", "fy", "fp", "filed",
              "accepted", "prevrpt"]  # fmt: skip
NUM_HEADER = ["adsh", "tag", "version", "ddate", "qtrs", "uom", "segments", "coreg", "value", "footnote"]
REV, RFC = rank.CONCEPTS[0], rank.CONCEPTS[1]
SIC_OF = {"A": 100, "B": 1311, "C": 1531, "D": 2066, "E": 4911, "F": 5411, "I": 7372}


def record(path: Path, data: bytes) -> Path:
    """Write a file and list it in the MANIFEST.json beside it, as a raw snapshot does."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    manifest = path.parent / "MANIFEST.json"
    files = json.loads(manifest.read_text())["files"] if manifest.exists() else {}
    files[path.name] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    manifest.write_text(json.dumps({"files": files}))
    return path


def sub(adsh: str, cik: int, name: str = "Co", sic: object = 2066, country: str = "US", state: str = "PA",
        form: str = "10-K", filed: str = "20260217", accepted: str = "2026-02-17 16:20:00") -> list:  # fmt: skip
    return [adsh, cik, name, sic, country, state, "X", form, "20251231", 2025, "FY", filed, accepted, 0]


def num(adsh: str, value: object, tag: str = REV, ddate: str = "20251231", version: str = "us-gaap/2025",
        qtrs: object = 4, uom: str = "USD", segments: str = "", coreg: str = "") -> list:  # fmt: skip
    return [adsh, tag, version, ddate, qtrs, uom, segments, coreg, value, ""]


def table(header: list, rows: list[list]) -> bytes:
    return ("\n".join("\t".join(str(v) for v in r) for r in [header, *rows]) + "\n").encode()


def zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def quarter(folder: Path, q: str, subs: list[list] = (), nums: list[list] = ()) -> Path:
    data = zip_bytes({"sub.txt": table(SUB_HEADER, list(subs)), "num.txt": table(NUM_HEADER, list(nums))})
    return record(folder / sec.file_name(sec.fsds_url(q)), data)


def fsds_folder(folder: Path, subs: list[list], nums: list[list]) -> Path:
    for q in fsds.QUARTERS:
        quarter(folder, q, *((subs, nums) if q == "2026q1" else ((), ())))
    return folder


def submissions(cik: int, years: list[str], files: list[str] = (), accepted: str | None = None) -> dict:
    """A submissions index with one 10-K per fiscal-year end, filed about 50 days later."""
    rows = [(f"0000{cik}-{y[2:4]}-000001", y, date.fromisoformat(y).replace(day=1).isoformat(),
             accepted or f"{y[:4]}-12-31T12:00:00.000Z") for y in years]  # fmt: skip
    recent = {"accessionNumber": [r[0] for r in rows], "form": ["10-K"] * len(rows),
              "reportDate": [r[1] for r in rows], "filingDate": [r[1] for r in rows],
              "acceptanceDateTime": [r[3] for r in rows]}  # fmt: skip
    return {"cik": str(cik), "filings": {"recent": recent, "files": [{"name": f} for f in files]}}


THREE = ["2025-12-31", "2024-12-31", "2023-12-31"]


def candidate(cik: int, group: str = "D", value: int = 100, pending: str = rank.UNVERIFIED) -> rank.Candidate:
    name = rank.group_of(SIC_OF[group])
    revenue = rank.Revenue(REV, value, date(2025, 12, 31), f"a{cik}", date(2026, 2, 17))
    return rank.Candidate(cik, f"Co {cik}", SIC_OF[group], "PA", name, revenue, pending=pending)


# --- the rule -----------------------------------------------------------------------------------------------------


def test_month_end_rounds_period_ends_as_the_data_sets_do():
    assert rank.month_end(date(2025, 1, 3)) == date(2024, 12, 31)  # a 52-53 week year ending early January
    assert rank.month_end(date(2026, 1, 2)) == date(2025, 12, 31)
    assert rank.month_end(date(2025, 5, 25)) == date(2025, 5, 31)
    assert rank.month_end(date(2025, 6, 15)) == date(2025, 6, 30)  # a tie goes to the later month end
    assert rank.month_end(date(2025, 6, 14)) == date(2025, 5, 31)


def test_groups_are_operating_divisions_with_trade_pooled():
    assert rank.group_of(100) == "A agriculture" and rank.group_of(1311) == "B mining"
    assert rank.group_of(5000) == rank.group_of(5999) == "F-G trade"
    assert rank.group_of(7372) == rank.group_of(8999) == "I services"
    for sic in (8880, 8888, 9100, 9721, 9995, 9999, 6021, 50):
        assert rank.group_of(sic) is None


def test_screen_reports_the_first_failed_check_in_order():
    rev = rank.Revenue(REV, 5, date(2025, 12, 31), "a", date(2026, 2, 1))
    assert rank.screen(1, "x", None, "US", "PA", rev).excluded == "no SIC code"
    assert rank.screen(1, "x", 6021, "GB", "", None).excluded == "financial (SIC 6021)"
    assert rank.screen(1, "x", 6798, "US", "PA", rev).excluded.startswith("financial")
    assert rank.screen(1, "x", 8888, "GB", "", None).excluded == "not an operating SIC group (SIC 8888)"
    assert rank.screen(1, "x", 9995, "US", "PA", rev).excluded.startswith("not an operating")
    assert rank.screen(1, "x", 2066, "CA", "ON", rev).excluded == "business address outside the US (CA ON)"
    assert rank.screen(1, "x", 2066, "US", "", rev).excluded.startswith("business address outside")
    assert rank.screen(1, "x", 2066, "US", "PR", rev).excluded.startswith("business address outside")
    assert rank.screen(1, "x", 2066, "US", "PA", None).excluded == "no FY2025 revenue"
    ok = rank.screen(1, "x", 2066, "US", "DC", rev)
    assert not ok.excluded and ok.pending == rank.UNVERIFIED and ok.group == "D manufacturing"
    assert rank.category("financial (SIC 6021)") == "financial"


def test_verify_counts_10k_years_usable_by_the_cutoff_close():
    c = candidate(1)
    assert rank.verify(c, None).pending == "submissions not downloaded"
    assert rank.verify(c, submissions(1, THREE)).pending == ""
    two = submissions(1, THREE[:2], files=["CIK0000000001-submissions-001.json"])
    assert rank.verify(c, two).pending == "older submissions pages needed: CIK0000000001-submissions-001.json"
    page = submissions(1, ["2023-12-31"])["filings"]["recent"]
    assert rank.verify(c, two, {"CIK0000000001-submissions-001.json": page}).pending == ""
    assert rank.verify(c, submissions(1, THREE[:2])).excluded == "fewer than 3 10-K fiscal years by the cutoff (2)"
    stale = rank.verify(c, submissions(1, ["2025-06-30", "2024-06-30", "2023-06-30"]))
    assert stale.excluded == "stale: latest 10-K fiscal year ends 2025-06-30 (before 2025-08-28)"
    assert not rank.verify(c, submissions(1, ["2025-08-31", "2024-08-31", "2023-08-31"])).excluded
    excluded = replace(c, excluded="financial (SIC 6021)")
    assert rank.verify(excluded, None) is excluded


def test_the_cutoff_is_the_early_close_on_2026_11_27():
    assert rank.CUTOFF_AT.isoformat() == "2026-11-27T18:00:00+00:00"  # 13:00 ET
    late = submissions(1, ["2026-08-31", "2025-08-31", "2024-08-31"])
    recent = late["filings"]["recent"]
    recent["filingDate"][0], recent["acceptanceDateTime"][0] = "2026-11-27", "2026-11-27T18:00:01.000Z"
    assert rank.ten_k_years([late]) == [date(2025, 8, 31), date(2024, 8, 31)]
    recent["acceptanceDateTime"][0] = "2026-11-27T17:59:59.000Z"  # usable at the 13:00 close, the cutoff itself
    assert rank.ten_k_years([late])[0] == date(2026, 8, 31)
    assert rank.usable(None, date(2026, 11, 25))  # filing date only: usable from the next close, 2026-11-27
    assert not rank.usable(None, date(2026, 11, 27))
    assert rank.usable(None, date(2026, 11, 18)) and rank.usable(None, date(1994, 3, 30))  # before the calendar's range
    old = submissions(1, ["1993-12-31"])["filings"]["recent"]
    old["filingDate"][0], old["acceptanceDateTime"][0] = "1994-03-30", "1994-03-30T00:00:00.000Z"
    assert rank.ten_k_years([submissions(1, THREE[:2]), old])[-1] == date(1993, 12, 31)
    recent["acceptanceDateTime"][0] = ""  # no acceptance time: usable only from the close after the filing date
    assert rank.ten_k_years([late])[0] == date(2025, 8, 31)


def test_caps_and_tiers_follow_the_releasable_lists():
    assert [rank._cap(p) for p in (1, 30, 31, 40, 41, 51, 61, 70)] == [10, 10, 13, 13, 16, 20, 23, 23]
    assert [rank._tier(p) for p in (1, 30, 31, 40, 41, 70)] == ["primary", "primary", "reserve 1", "reserve 1",
                                                              "reserve 2", "reserve 4"]  # fmt: skip
    # design v2 (D-221): one batch of 100 released whole, then spare candidates only
    assert rank.DESIGNS == {"v1": 70, "v2": 170}
    assert [rank._cap(p) for p in (71, 170, 171, 180, 181)] == [56, 56, 60, 60, 63]
    assert [rank._tier(p) for p in (71, 170, 171)] == ["extension 1", "extension 1", "not released"]


def test_design_v2_keeps_the_first_70_and_adds_one_batch_of_100():
    cands = [candidate(1000 * k + i, g, 10_000 - 10 * i - k) for k, g in enumerate("ABCDEFI") for i in range(30)]
    v1, v2 = rank.rank(cands), rank.rank(cands, rank.DESIGNS["v2"])
    assert len(v1) == 70 and len(v2) == 170 and v2[:70] == v1
    assert {r.tier for r in v2[70:]} == {"extension 1"} and not any(r.tier == "extension 1" for r in v2[:70])
    # a dominant group stops at a third of the 170 places
    cands = [c for c in cands if c.group[0] in "ABC"] + [candidate(9000 + i, "D", 90_000 - i) for i in range(200)]
    counts = [r.candidate.group[0] for r in rank.rank(cands, rank.DESIGNS["v2"])].count("D")
    assert counts == 56


def test_rank_rotates_groups_largest_first_within_the_caps():
    cands = [candidate(100 + i, g, 1000 - 10 * i - k) for k, g in enumerate("ABCDEFI") for i in range(15)]
    ranked = rank.rank(cands)
    assert [r.position for r in ranked] == list(range(1, 71))
    assert [r.candidate.group[0] for r in ranked[:7]] == list("ABCDEFI")  # one head per group, largest first
    for size in (30, 40, 50, 60, 70):
        counts: dict[str, int] = {}
        for r in ranked[:size]:
            counts[r.candidate.group] = counts.get(r.candidate.group, 0) + 1
        assert max(counts.values()) <= size // 3


def test_rank_caps_a_dominant_group_and_stops_when_no_group_can_take_a_place():
    cands = [candidate(i, "D", 10_000 - i) for i in range(80)] + [candidate(500 + i, "I", 50 - i) for i in range(5)]
    cands += [candidate(600 + i, "B", 40 - i) for i in range(3)]
    ranked = rank.rank(cands)
    assert len(ranked) == 18  # ten manufacturers, five services, three mining: the next place would break the cap
    assert [r.candidate.group[0] for r in ranked].count("D") == 10
    excluded = replace(candidate(9, "I", 10**9), excluded="financial (SIC 6021)")
    assert excluded not in [r.candidate for r in rank.rank([*cands, excluded])]


def test_rank_breaks_revenue_ties_by_cik():
    ranked = rank.rank([candidate(7, "D", 5), candidate(3, "D", 5), candidate(5, "I", 5)])
    assert [r.candidate.cik for r in ranked] == [3, 5, 7]


def test_counted_searches_down_from_30_to_20_within_each_cap():
    def admitted(sizes: dict[str, int]) -> list[rank.Ranked]:
        cands = [candidate(1000 * k + i, g, 100 - i) for k, (g, n) in enumerate(sizes.items()) for i in range(n)]
        return [rank.Ranked(p, rank._tier(p), c) for p, c in enumerate(cands, start=1)]

    assert len(rank.counted(admitted({"A": 7, "B": 7, "C": 7}))) == 21  # 21 fits a cap of 7; 20 would not (cap 6)
    assert rank.counted(admitted({"A": 7, "B": 7, "C": 6})) == []
    kept = rank.counted(admitted({"D": 12, "I": 10, "B": 10}))
    assert len(kept) == 30 and sum(r.candidate.group[0] == "D" for r in kept) == 10
    assert [r.position for r in kept if r.candidate.group[0] == "D"] == list(range(1, 11))  # highest ranked kept
    assert len(rank.counted(admitted({g: 5 for g in "ABCDEFI"}))) == 30
    assert len(rank.counted(admitted({"A": 6, "B": 6, "C": 6, "D": 2}))) == 20  # only the floor itself fits


# --- the data sets ------------------------------------------------------------------------------------------------


def test_read_quarter_keeps_only_consolidated_annual_usd_revenue_of_10ks(tmp_path):
    subs = [sub("k1", 1), sub("q1", 1, form="10-Q")]
    nums = [num("k1", 500), num("k1", 1, version="0000000001-26-000001"), num("k1", 2, qtrs=1), num("k1", 3, uom="EUR"),
            num("k1", 4, segments="ProductOrServiceAxis=X;"), num("k1", 5, coreg="Sub"), num("k1", 6, ddate="20241231"),
            num("k1", 7, tag="NetIncomeLoss"), num("q1", 8), num("k1", "")]  # fmt: skip
    filings, facts = fsds.read_quarter(quarter(tmp_path, "2026q1", subs, nums))
    assert [f.adsh for f in filings] == ["k1"]
    assert facts == [fsds.Fact("k1", REV, date(2025, 12, 31), 500)]


def test_read_quarter_refuses_unrecorded_or_malformed_zips(tmp_path, monkeypatch):
    good = quarter(tmp_path / "a", "2026q1", [sub("k1", 1)], [num("k1", 5)])
    good.write_bytes(good.read_bytes() + b"x")
    with pytest.raises(archive.ArchiveRefused, match="do not match"):
        fsds.read_quarter(good)
    bad = record(tmp_path / "b" / "q.zip", zip_bytes({"sub.txt": table(SUB_HEADER[:-3], [])}))
    with pytest.raises(archive.ArchiveRefused, match=r"num\.txt missing"):
        fsds.read_quarter(bad)
    short = record(tmp_path / "c" / "q.zip", zip_bytes({"sub.txt": table(SUB_HEADER[:-3], []), "num.txt": b""}))
    with pytest.raises(archive.ArchiveRefused, match="columns missing: filed, accepted"):
        fsds.read_quarter(short)
    ragged = record(tmp_path / "d" / "q.zip", zip_bytes({"sub.txt": table(SUB_HEADER, [sub("k1", 1)[:-1]]),
                                                       "num.txt": table(NUM_HEADER, [])}))  # fmt: skip
    with pytest.raises(archive.ArchiveRefused, match=r"sub\.txt line 2: 13 fields, the header has 14"):
        fsds.read_quarter(ragged)
    long = record(tmp_path / "e" / "q.zip", zip_bytes({"sub.txt": table(SUB_HEADER, [[*sub("k1", 1), "x"]]),
                                                     "num.txt": table(NUM_HEADER, [])}))  # fmt: skip
    with pytest.raises(archive.ArchiveRefused, match="15 fields, the header has 14"):
        fsds.read_quarter(long)
    stray = record(tmp_path / "f" / "q.zip", zip_bytes({"sub.txt": table(SUB_HEADER, [sub('"k1"x', 1)]),
                                                      "num.txt": table(NUM_HEADER, [])}))  # fmt: skip
    with pytest.raises(archive.ArchiveRefused, match=r"sub\.txt line 2: .+ expected after"):
        fsds.read_quarter(stray)
    big = record(tmp_path / "g" / "q.zip", zip_bytes({"sub.txt": table(SUB_HEADER, [sub("k1", 1)] * 50),
                                                    "num.txt": table(NUM_HEADER, [])}))  # fmt: skip
    monkeypatch.setattr(fsds, "MAX_ENTRY_BYTES", 2_000)
    with pytest.raises(archive.ArchiveRefused, match=r"sub\.txt: larger than the reader allows"):
        fsds.read_quarter(big)
    with pytest.raises(ValueError, match="data sets missing"):
        fsds.quarter_files(tmp_path / "a")


def test_a_quoted_field_may_hold_a_tab(tmp_path):
    """SEC quotes a field that holds a tab (axis members of fund filers); it is one field, and the row is kept."""
    nums = [num("k1", 7, segments='"InvestmentIdentifier=Loan A,\tFirst lien;"'), num("k1", 9)]
    filings, facts = fsds.read_quarter(quarter(tmp_path, "2026q1", [sub("k1", 1, name='"Tab\tCo"')], nums))
    assert filings[0].name == "Tab\tCo" and [f.value for f in facts] == [9]


def test_candidates_take_concept_precedence_then_the_latest_filing():
    q1 = (
        [fsds.Filing("old", 1, "Old Name", 2066, "US", "PA", date(2026, 2, 1), "2026-02-01 10:00:00")],
        [fsds.Fact("old", REV, date(2025, 12, 31), 100), fsds.Fact("old", RFC, date(2025, 12, 31), 999)],
    )
    q2 = (
        [
            fsds.Filing("new", 1, "New Name", 2066, "US", "NY", date(2026, 9, 1), "2026-09-01 10:00:00"),
            fsds.Filing("gis", 2, "May Co", 2040, "US", "MN", date(2026, 7, 1), "2026-07-01 10:00:00"),
            fsds.Filing("nil", 3, "No Revenue", 2040, "US", "MN", date(2026, 7, 1), "2026-07-01 10:00:00"),
            fsds.Filing("k4b", 4, "Switcher", 2040, "US", "MN", date(2026, 7, 1), "2026-07-01 10:00:00"),
        ],
        [
            fsds.Fact("new", REV, date(2025, 12, 31), 110),
            fsds.Fact("new", RFC, date(2025, 12, 31), 5),
            fsds.Fact("gis", RFC, date(2025, 5, 31), 77),
            fsds.Fact("k4b", RFC, date(2025, 12, 31), 41),
        ],
    )
    q1[0].append(fsds.Filing("k4a", 4, "Switcher", 2040, "US", "MN", date(2026, 2, 1), "2026-02-01 10:00:00"))
    q1[1].append(fsds.Fact("k4a", REV, date(2025, 12, 31), 40))  # fmt: skip
    got = {c.cik: c for c in fsds.candidates([q1, q2])}
    assert got[1].name == "New Name" and got[1].state == "NY"
    assert (got[1].revenue.concept, got[1].revenue.value, got[1].revenue.accn) == (REV, 110, "new")
    assert got[2].revenue.year_end == date(2025, 5, 31) and got[2].revenue.value == 77
    assert got[3].excluded == "no FY2025 revenue"
    assert (got[4].revenue.concept, got[4].revenue.value) == (REV, 40)  # precedence first, even over a later 10-K


# --- the pool and the guard ---------------------------------------------------------------------------------------


def order(n: int) -> list[rank.Ranked]:
    cands = [candidate(1000 + i, "ABCDEFI"[i % 7], 10**6 - i) for i in range(n)]
    return pool.prelim_order(cands)


def test_blocks_of_50_follow_the_preliminary_order(tmp_path):
    o = order(120)
    rows = pool.add_block(o, [])
    assert [r.prelim_rank for r in rows] == list(range(1, 51)) and {r.block for r in rows} == {1}
    rows = pool.add_block(o, pool.add_block(o, rows))
    assert len(rows) == 120 and rows[-1].block == 3
    with pytest.raises(ValueError, match="no candidates left"):
        pool.add_block(o, rows)
    with pytest.raises(ValueError, match="does not match the data sets' order"):
        pool.add_block(order(120)[::-1], rows[:50])
    path = tmp_path / "pool.csv"
    pool.write_pool(rows, path)
    assert pool.read_pool(path) == rows
    assert pool.read_pool(tmp_path / "none.csv") == []


@pytest.mark.parametrize(("change", "message"), [
    (lambda r: r[1].update(status="maybe"), "status must be pending or approved"),
    (lambda r: r[1].update(status="approved"), "needs approved_by and approved_on"),
    (lambda r: r[1].update(approved_on="14/12/2026"), "line 3"),
    (lambda r: r[1].update(prelim_rank="5"), "must run 1, 2, 3"),
    (lambda r: r[1].update(block="2"), "block must be"),
    (lambda r: r[1].update(cik=r[0]["cik"]), "a CIK appears twice"),
])  # fmt: skip
def test_the_pool_file_is_checked_when_read(tmp_path, change, message):
    path = tmp_path / "pool.csv"
    pool.write_pool(pool.add_block(order(3), []), path)
    with open(path, newline="") as fh:
        data = list(csv.DictReader(fh))
    change(data)
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=pool.FIELDS)
        w.writeheader()
        w.writerows(data)
    with pytest.raises(ValueError, match=message):
        pool.read_pool(path)
    path.write_text("cik,status\n")
    with pytest.raises(ValueError, match="columns must be"):
        pool.read_pool(path)


def test_written_plans_load_as_ingest_plans(tmp_path):
    rows = pool.add_block(order(3), [])
    path = tmp_path / "b1.toml"
    path.write_text(pool.plan_text(rows, 1))
    plan = ingest_plan.load(path)
    assert [c.ticker for c in plan.companies] == ["CIK1000", "CIK1001", "CIK1002"]
    urls = [i.url for items in plan.items("sec").values() for i in items]
    assert urls == [sec.submissions_url(c) for c in (1000, 1001, 1002)]
    path.write_text(pool.pages_text(1, {1001: ("Co\n1001", ["CIK0000001001-submissions-001.json"])}))
    items = ingest_plan.load(path).items("sec")
    assert [i.url for i in items["cik1001"]] == ["https://data.sec.gov/submissions/CIK0000001001-submissions-001.json"]


def test_the_guard_allows_approved_candidates_and_approved_peers_only(tmp_path):
    rows = pool.add_block(order(3), [])
    rows[0] = replace(rows[0], status="approved", approved_by="Guohuan", approved_on="2026-12-15")
    pool_path, peers = tmp_path / "pool.csv", tmp_path / "peers.csv"
    pool.write_pool(rows, pool_path)
    plan_path = tmp_path / "plan.toml"

    def plan(*ciks: int) -> ingest_plan.IngestPlan:
        plan_path.write_text("".join(f'[[sec.company]]\ncik = {c}\nticker = "CIK{c}"\nsubmissions = true\n'
                                     for c in ciks))  # fmt: skip
        return ingest_plan.load(plan_path)

    pool.require_approved(plan(47111, 1000), peers, pool_path)
    with pytest.raises(ValueError, match="not an approved universe candidate"):
        pool.require_approved(plan(1000, 1001), peers, pool_path)
    with pytest.raises(ValueError, match="not an approved universe candidate"):
        pool.require_approved(plan(1000), peers, tmp_path / "none.csv")


def test_the_ingest_plan_accepts_data_set_quarters_and_older_pages(tmp_path):
    path = tmp_path / "p.toml"
    path.write_text('[sec]\nfsds = ["2025q1", "2026q3"]\n')
    items = ingest_plan.load(path).items("sec")
    assert [i.url for i in items["fsds"]] == [sec.fsds_url("2025q1"), sec.fsds_url("2026q3")]
    assert items["fsds"][0].name == "files__dera__data__financial-statement-data-sets__2025q1.zip"
    for bad, message in (('fsds = ["2025Q1"]', "quarter like 2025q1"), ('fsds = ["2025q1", "2025q1"]', "duplicate"),
                         ('fsds = "2025q1"', "quarter like")):  # fmt: skip
        path.write_text(f"[sec]\n{bad}\n")
        with pytest.raises(ValueError, match=message):
            ingest_plan.load(path)
    path.write_text('[[sec.company]]\ncik = 5\nticker = "FSDS"\n')
    with pytest.raises(ValueError, match="reserved"):
        ingest_plan.load(path)
    path.write_text(
        '[[sec.company]]\ncik = 5\nticker = "CIK5"\nsubmission_pages = ["CIK0000000006-submissions-001.json"]\n'
    )
    with pytest.raises(ValueError, match="submission_pages must be names like CIK0000000005"):
        ingest_plan.load(path)


# --- the commands -------------------------------------------------------------------------------------------------


def universe_data(tmp_path: Path, each: int = 12) -> tuple[Path, dict[int, str]]:
    """84 eligible filers, twelve in each of the seven groups, plus three that the as-filed checks exclude."""
    subs, nums, names = [], [], {}
    for k, g in enumerate("ABCDEFI"):
        for i in range(each):
            cik = 10_000 + 100 * k + i
            names[cik] = f"{g} Co {i}"
            subs.append(sub(f"a{cik}", cik, names[cik], SIC_OF[g]))
            nums.append(num(f"a{cik}", 10**9 - 1000 * i - k))
    subs += [sub("bank", 1, "Bank", 6021), sub("abroad", 2, "Abroad", 2066, "GB", ""), sub("none", 3, "None")]
    nums += [num("bank", 10**12), num("abroad", 10**12)]
    return fsds_folder(tmp_path / "fsds", subs, nums), names


def download(raw: Path, ciks: list[int], special: dict[int, dict] | None = None) -> None:
    for cik in ciks:
        data = (special or {}).get(cik) or submissions(cik, THREE)
        record(raw / "2026-12-15" / f"cik{cik}" / sec.file_name(sec.submissions_url(cik)), json.dumps(data).encode())


def test_pool_and_rank_commands_verify_block_by_block(tmp_path, capsys):
    folder, _ = universe_data(tmp_path)
    raw, plans, pool_path = tmp_path / "raw", tmp_path / "configs", tmp_path / "pool.csv"
    plans.mkdir()
    base = ["--fsds", str(folder), "--pool", str(pool_path), "--raw", str(raw)]
    assert cli.main(["universe", "pool", *base, "--plans", str(plans)]) == 0
    assert "block 1: preliminary ranks 1-50 added" in capsys.readouterr().out
    rows = pool.read_pool(pool_path)
    assert len(rows) == 50 and {r.status for r in rows} == {"pending"}
    assert len(ingest_plan.load(plans / "ingest_universe_b1.toml").companies) == 50
    assert cli.main(["universe", "pool", *base, "--plans", str(plans)]) == cli.EXIT_NOT_FOUND
    assert "download block 1 first" in capsys.readouterr().err

    assert cli.main(["universe", "rank", *base]) == cli.EXIT_QA_FAILED
    out = capsys.readouterr()
    assert "87 10-K filers in the data sets: 84 pass" in out.out and "not final" in out.err
    assert "as-filed exclusions: business address outside the US 1, financial 1, no FY2025 revenue 1" in out.out

    first, second = rows[0].cik, rows[1].cik
    page = f"CIK{first:010d}-submissions-001.json"
    stale = submissions(second, ["2025-06-30", "2024-06-30", "2023-06-30"])
    download(raw, [r.cik for r in rows], {first: submissions(first, THREE[:2], files=[page]), second: stale})
    assert cli.main(["universe", "pool", *base, "--plans", str(plans)]) == 0
    assert "1 candidates need older submissions pages" in capsys.readouterr().out
    assert ingest_plan.load(plans / "ingest_universe_b1_pages.toml").companies[0].submission_pages == (page,)
    older = submissions(first, ["2023-12-31"])["filings"]["recent"]
    record(
        raw / "2026-12-16" / f"cik{first}" / sec.file_name(sec.submissions_page_url(page)), json.dumps(older).encode()
    )

    assert cli.main(["universe", "pool", *base, "--plans", str(plans)]) == 0
    assert "block 2: preliminary ranks 51-84 added" in capsys.readouterr().out
    download(raw, [r.cik for r in pool.read_pool(pool_path)[50:]])
    written = tmp_path / "ranked.csv"
    assert cli.main(["universe", "rank", *base, "--write", str(written)]) == 0
    out = capsys.readouterr().out
    assert f"excluded on verification: {second}" in out and "stale" in out
    with open(written, newline="") as fh:
        ranked = list(csv.DictReader(fh))
    assert len(ranked) == 71 and ranked[69]["position"] == "70" and ranked[70]["status"].startswith("excluded: stale")
    assert {r["status"] for r in ranked[:70]} == {"verified"}
    assert cli.main(["universe", "pool", *base, "--plans", str(plans)]) == 0
    assert "the pool is not widened" in capsys.readouterr().out
    assert len(pool.read_pool(pool_path)) == 84


def test_design_v2_adds_every_block_its_places_need_and_leaves_v1_alone(tmp_path, capsys):
    folder, _ = universe_data(tmp_path, each=30)  # 210 eligible filers
    raw, plans, pool_path = tmp_path / "raw", tmp_path / "configs", tmp_path / "pool.csv"
    plans.mkdir()
    base = ["--fsds", str(folder), "--pool", str(pool_path), "--raw", str(raw)]
    order_ = pool.prelim_order(fsds.load(folder))
    first = pool.add_block(order_, pool.add_block(order_, []))
    pool.write_pool(first, pool_path)
    download(raw, [r.cik for r in first])
    v1 = tmp_path / "v1.csv"
    assert cli.main(["universe", "rank", *base, "--write", str(v1)]) == 0
    capsys.readouterr()
    assert cli.main(["universe", "pool", *base, "--plans", str(plans)]) == 0
    assert "the first 70 places are all verified" in capsys.readouterr().out and len(pool.read_pool(pool_path)) == 100

    assert cli.main(["universe", "pool", *base, "--plans", str(plans), "--design", "v2"]) == 0
    out = capsys.readouterr().out
    assert "ranks 101-150 added" in out and "ranks 151-200 added" in out
    rows = pool.read_pool(pool_path)
    assert rows[:100] == first and len(rows) == 200 and {r.status for r in rows[100:]} == {"pending"}
    assert [len(ingest_plan.load(plans / f"ingest_universe_b{b}.toml").companies) for b in (3, 4)] == [50, 50]
    assert sorted(p.name for p in plans.iterdir()) == ["ingest_universe_b3.toml", "ingest_universe_b4.toml"]
    assert cli.main(["universe", "pool", *base, "--plans", str(plans), "--design", "v2"]) == cli.EXIT_NOT_FOUND
    assert "download block 3 and 4 first" in capsys.readouterr().err
    assert cli.main(["universe", "rank", *base, "--design", "v2"]) == cli.EXIT_QA_FAILED
    assert "not final" in capsys.readouterr().err

    stale = submissions(rows[120].cik, ["2025-06-30", "2024-06-30", "2023-06-30"])
    download(raw, [r.cik for r in rows[100:]], {rows[120].cik: stale})
    v2 = tmp_path / "v2.csv"
    assert cli.main(["universe", "rank", *base, "--design", "v2", "--write", str(v2)]) == 0
    with open(v2, newline="") as fh:
        listed = [r for r in csv.DictReader(fh) if r["position"]]
    assert v2.read_text().startswith(v1.read_text()) and len(listed) == 170
    ciks = [int(r["cik"]) for r in listed]
    assert rows[120].cik not in ciks and {r.cik for r in rows[:170]} - set(ciks) == {rows[120].cik}
    again = tmp_path / "v1_again.csv"  # v2's blocks, one of them holding an exclusion, do not reach v1's file (BAE3)
    assert cli.main(["universe", "rank", *base, "--write", str(again)]) == 0
    assert again.read_bytes() == v1.read_bytes() and "excluded: stale" in v2.read_text()
    assert {r["tier"] for r in listed[70:]} == {"extension 1"} and {r["status"] for r in listed} == {"verified"}
    capsys.readouterr()
    assert cli.main(["universe", "pool", *base, "--plans", str(plans), "--design", "v2"]) == 0
    assert "the first 170 places are all verified" in capsys.readouterr().out


def test_design_v1s_pool_is_closed_at_two_blocks(tmp_path, capsys):
    folder, _ = universe_data(tmp_path, each=30)
    raw, pool_path = tmp_path / "raw", tmp_path / "pool.csv"
    order_ = pool.prelim_order(fsds.load(folder))
    rows = pool.add_block(order_, pool.add_block(order_, []))
    pool.write_pool(rows, pool_path)
    stale = submissions(1, ["2025-06-30", "2024-06-30", "2023-06-30"])
    download(raw, [r.cik for r in rows], {r.cik: {**stale, "cik": r.cik} for r in rows[:40]})  # 60 left for 70 places
    before = pool_path.read_bytes()
    rc = cli.main(["universe", "pool", "--fsds", str(folder), "--pool", str(pool_path), "--raw", str(raw), "--plans",
                   str(tmp_path)])  # fmt: skip
    assert rc == cli.EXIT_NOT_FOUND and "closed at block 2" in capsys.readouterr().err
    assert pool_path.read_bytes() == before


def test_a_list_too_short_for_its_design_is_refused(tmp_path, capsys):
    folder, _ = universe_data(tmp_path)  # 84 eligible filers cannot fill 170 places
    raw, pool_path = tmp_path / "raw", tmp_path / "pool.csv"
    order_ = pool.prelim_order(fsds.load(folder))
    rows = pool.add_block(order_, pool.add_block(order_, []))
    pool.write_pool(rows, pool_path)
    download(raw, [r.cik for r in rows])
    base = ["--fsds", str(folder), "--pool", str(pool_path), "--raw", str(raw), "--design", "v2"]
    assert cli.main(["universe", "rank", *base]) == cli.EXIT_QA_FAILED
    assert "fewer than 170 can be ranked" in capsys.readouterr().err
    assert cli.main(["universe", "pool", *base, "--plans", str(tmp_path)]) == cli.EXIT_QA_FAILED
    assert "only 84 of 170 places can be filled" in capsys.readouterr().err


def test_pool_refuses_when_the_data_sets_no_longer_match(tmp_path, capsys):
    folder, _ = universe_data(tmp_path)
    rows = pool.add_block(order(60), [])
    pool.write_pool(rows, tmp_path / "pool.csv")
    rc = cli.main(["universe", "pool", "--fsds", str(folder), "--pool", str(tmp_path / "pool.csv"), "--raw",
                   str(tmp_path / "raw"), "--plans", str(tmp_path)])  # fmt: skip
    assert rc == cli.EXIT_NOT_FOUND and "is not a candidate in the data sets" in capsys.readouterr().err


def test_the_newest_snapshot_of_each_submissions_file_is_read(tmp_path):
    raw = tmp_path / "raw"
    name = sec.file_name(sec.submissions_url(7))
    record(raw / "2026-12-14" / "cik7" / name, json.dumps(submissions(7, THREE[:1])).encode())
    record(raw / "2026-12-14-2" / "cik7" / name, json.dumps(submissions(7, THREE)).encode())
    record(raw / "2026-12-09" / "other" / name, json.dumps(submissions(7, [])).encode())
    main, pages = pool.submissions_of(raw, 7)
    assert len(main["filings"]["recent"]["form"]) == 3 and pages == {}
    assert pool.submissions_of(raw, 8) == (None, {})
    (raw / "2026-12-14-2" / "cik7" / name).write_text("{}")
    with pytest.raises(archive.ArchiveRefused, match="do not match"):
        pool.submissions_of(raw, 7)


def test_manifests_without_sizes_are_checked_by_hash_alone(tmp_path):
    path = tmp_path / "f.json"
    path.write_bytes(b"{}")
    entry = {"sha256": hashlib.sha256(b"{}").hexdigest()}
    (tmp_path / "MANIFEST.json").write_text(json.dumps({"files": {"f.json": entry}}))
    assert archive.verified_bytes(path) == b"{}"
    (tmp_path / "MANIFEST.json").write_text(json.dumps({"files": {"f.json": {**entry, "bytes": 3}}}))
    with pytest.raises(archive.ArchiveRefused, match="do not match"):
        archive.verified_bytes(path)


def test_a_live_ingest_fetches_approved_candidates_only(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SEC_USER_AGENT", "test agent")
    rows = pool.add_block(order(2), [])
    rows[0] = replace(rows[0], status="approved", approved_by="Guohuan", approved_on="2026-12-15")
    pool_path = tmp_path / "pool.csv"
    pool.write_pool(rows, pool_path)
    plan_path = tmp_path / "plan.toml"
    text = pool.plan_text(rows, 1).replace('"data/raw"', f'"{tmp_path / "raw"}"')
    plan_path.write_text(text.replace('"data/manifests"', f'"{tmp_path / "man"}"'))
    base = ["ingest", "--config", str(plan_path), "--source", "sec", "--pool", str(pool_path),
            "--peers", str(tmp_path / "none.csv")]  # fmt: skip
    monkeypatch.setattr(snapshot, "http_get", lambda *a: pytest.fail("a request was made for a pending candidate"))
    assert cli.main(base) == cli.EXIT_NOT_FOUND
    err = capsys.readouterr().err
    assert err.rstrip().endswith("not an approved universe candidate in " + str(pool_path) + " either (D-132): CIK1001")
    pool.write_pool([replace(r, status="approved", approved_by="Guohuan", approved_on="2026-12-15") for r in rows],
                    pool_path)  # fmt: skip
    monkeypatch.setattr(snapshot, "http_get", lambda url, headers: (b"{}", url))
    assert cli.main(base) == 0
    assert len(list((tmp_path / "raw").rglob("submissions__CIK*.json"))) == 2


def test_ten_ks_take_one_usable_filing_per_year_the_later_when_filed_twice():
    first = submissions(1, ["2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"])
    recent = first["filings"]["recent"]
    for key, value in (("accessionNumber", "0000000001-25-000009"), ("form", "10-K"), ("reportDate", "2024-12-31"),
                       ("filingDate", "2025-03-01"), ("acceptanceDateTime", "2025-03-01T12:00:00.000Z")):  # fmt: skip
        recent[key].append(value)  # the 2024 10-K filed again
    for key, value in (("accessionNumber", "0000000001-25-000010"), ("form", "10-K/A"), ("reportDate", "2023-12-31"),
                       ("filingDate", "2025-04-01"), ("acceptanceDateTime", "2025-04-01T12:00:00.000Z")):  # fmt: skip
        recent[key].append(value)  # an amendment is not a 10-K
    late = submissions(1, ["2026-09-30"], accepted="2026-11-27T19:00:00.000Z")  # after the 13:00 ET early close
    late["filings"]["recent"]["filingDate"] = ["2026-11-27"]
    got = rank.ten_ks([first, late])
    assert [k.year_end.isoformat() for k in got] == ["2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"]
    assert got[1].accession == "0000000001-25-000009" and got[1].filed == date(2025, 3, 1)
    assert got[2].accession == "00001-23-000001"
    assert rank.ten_k_years([first]) == [k.year_end for k in got]


def ranked_files(tmp_path: Path, rows: list[dict]) -> tuple[Path, Path]:
    ranked = tmp_path / "ranked.csv"
    fields = ["position", "tier", "cik", "name", "sic_group", "revenue", "concept", "year_end", "accession", "status"]
    with open(ranked, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows({f: r.get(f, "") for f in fields} for r in rows)
    digest = hashlib.sha256(ranked.read_bytes()).hexdigest()
    approvals = tmp_path / "approved.csv"
    approvals.write_text(f"file,sha256,approved_by,approved_on,decision\n{ranked},{digest},Guohuan,2026-12-14,D-136\n")
    return ranked, approvals


def place(position: int, cik: int, tier: str = "primary", status: str = "verified") -> dict:
    return {"position": position, "tier": tier, "cik": cik, "name": f"Co   {cik}", "status": status}


def test_the_xbrl_plan_needs_exactly_the_approved_list(tmp_path):
    ranked, approvals = ranked_files(tmp_path, [place(1, 7)])
    assert filings.require_approved(ranked, approvals) == hashlib.sha256(ranked.read_bytes()).hexdigest()
    ranked.write_text(ranked.read_text().replace("Co   7", "Co   8"))
    with pytest.raises(ValueError, match=r"is not the list Guohuan approved"):
        filings.require_approved(ranked, approvals)
    ranked, approvals = ranked_files(tmp_path, [place(1, 7)])
    approvals.write_text(approvals.read_text().replace("Guohuan,", ","))
    with pytest.raises(ValueError, match="every approval needs"):
        filings.require_approved(ranked, approvals)
    approvals.write_text("file,sha256,approved_by,approved_on\n")
    with pytest.raises(ValueError, match="header must be"):
        filings.require_approved(ranked, approvals)


def test_the_ranked_list_must_be_complete_and_verified(tmp_path):
    ranked, _ = ranked_files(tmp_path, [place(1, 7), place(3, 8)])
    with pytest.raises(ValueError, match="positions must run"):
        filings.read_ranked(ranked)
    ranked, _ = ranked_files(tmp_path, [place(1, 7), place(2, 8, status="not verified yet")])
    with pytest.raises(ValueError, match="places not verified: 2"):
        filings.read_ranked(ranked)


def test_xbrl_plan_writes_each_issuers_latest_three_10ks(tmp_path, capsys):
    raw, page = tmp_path / "raw", "CIK0000100010-submissions-001.json"
    data = {100007: submissions(100007, ["2026-06-30", *THREE]), 100008: submissions(100008, THREE),
            100009: submissions(100009, THREE[:2]),
            100010: submissions(100010, ["2025-06-30"], files=[page])}  # fmt: skip
    for cik, d in data.items():
        record(raw / "2026-12-15" / f"cik{cik}" / sec.file_name(sec.submissions_url(cik)), json.dumps(d).encode())
    older = submissions(100010, ["2024-06-30", "2023-06-30"])["filings"]["recent"]
    record(
        raw / "2026-12-15-2" / "cik100010" / sec.file_name(sec.submissions_page_url(page)), json.dumps(older).encode()
    )
    rows = [place(1, 100007), place(2, 100008), place(3, 100010), place(4, 100009, "reserve 1"),
            place(5, 100011, "reserve 2")]  # fmt: skip
    ranked, approvals = ranked_files(tmp_path, rows)
    base = ["universe", "xbrl-plan", "--ranked", str(ranked), "--approvals", str(approvals), "--raw", str(raw),
            "--plans", str(tmp_path)]  # fmt: skip
    assert cli.main([*base, "--tier", "primary"]) == 0
    assert "primary: 3 issuers, 9 10-K XBRL zips" in capsys.readouterr().out
    loaded = ingest_plan.load(tmp_path / "ingest_universe_xbrl_primary.toml")
    docs = {c.cik: c.documents for c in loaded.companies}
    assert [c.ticker for c in loaded.companies] == ["CIK100007", "CIK100008", "CIK100010"]
    assert not any(c.submissions or c.companyfacts for c in loaded.companies)
    assert docs[100007] == tuple(filings.zip_path(100007, f"0000100007-{y}-000001") for y in ("26", "25", "24"))
    assert docs[100010] == tuple(filings.zip_path(100010, f"0000100010-{y}-000001") for y in ("25", "24", "23"))
    assert docs[100008][0] == "Archives/edgar/data/100008/000010000825000001/0000100008-25-000001-xbrl.zip"
    assert cli.main([*base, "--tier", "reserve-1"]) == 1
    assert "CIK 100009: 2 10-K fiscal years usable by the cutoff, not 3" in capsys.readouterr().err
    assert cli.main([*base, "--tier", "reserve-2"]) == 1
    assert "CIK 100011: submissions index not downloaded" in capsys.readouterr().err
    assert cli.main([*base, "--tier", "reserve-3"]) == 1
    assert "no ranked places in reserve 3" in capsys.readouterr().err
    assert "release of data/curated/ranked.csv" in (tmp_path / "ingest_universe_xbrl_primary.toml").read_text()
    assert cli.main([*base, "--tier", "extension-1"]) == 1  # a list without design v2's batch
    assert "no ranked places in extension 1" in capsys.readouterr().err
    with pytest.raises(ValueError, match="not an accession number"):
        filings.zip_path(7, "00007-26-000001")
    ranked.write_text(ranked.read_text() + "6,reserve 4,100012,Co,,,,,,verified\n")
    assert cli.main([*base, "--tier", "primary"]) == 1
    assert "is not the list Guohuan approved" in capsys.readouterr().err


def test_the_v2_list_and_its_plan_are_the_approved_ones():
    """The committed files: v2 starts with v1's rows, Guohuan approved exactly it, and the plan holds places 71-170."""
    v1, v2 = filings.RANKED.read_text(), filings.RANKED_V2.read_text()
    assert v2.startswith(v1) and filings.require_approved(filings.RANKED_V2, filings.APPROVALS_V2)
    with pytest.raises(ValueError, match="is not the list Guohuan approved"):  # v1's approval does not cover v2
        filings.require_approved(filings.RANKED_V2)
    round6 = json.loads(Path("data/curated/universe_gate/round6_reserve4.manifest.json").read_text())
    for key, path in (("ranked", filings.RANKED), ("approvals", filings.APPROVALS)):  # v1's files, as judged (BAD3)
        assert hashlib.sha256(path.read_bytes()).hexdigest() == round6[key]["sha256"]
    listed = filings.read_ranked(filings.RANKED_V2)
    assert [(r["tier"]) for r in listed] == [rank._tier(p) for p in range(1, 171)]
    plan = ingest_plan.load(Path("configs/ingest_universe_xbrl_extension-1.toml"))
    assert [c.cik for c in plan.companies] == [int(r["cik"]) for r in listed[70:]]
    assert {len(c.documents) for c in plan.companies} == {3} and len({c.cik for c in plan.companies}) == 100
    pool.require_approved(plan)


GROUPS5 = ["A agriculture", "B mining", "C construction", "D manufacturing", "E transport"]


def gate_world(
    tmp_path: Path, outcomes: dict[int, str], download: set[str], groups: dict[int, str] | None = None, skip: int = 0
):
    """70 ranked places (CIK 100001..100070), each issuer's index downloaded, and the zips of the tiers named in
    `download` recorded; `outcomes` gives each CIK's fake gate result (default fail)."""
    raw = tmp_path / "raw"
    rows = []
    for pos in range(1, 71):
        cik = 100000 + pos
        tier = "primary" if pos <= 30 else f"reserve {(pos - 31) // 10 + 1}"
        group = (groups or {}).get(cik, GROUPS5[pos % 5] if pos <= 30 else f"{'FGHIJ'[pos % 5]} other")
        rows.append({**place(pos, cik, tier), "sic_group": group})
        index = raw / "2026-12-15" / f"cik{cik}" / sec.file_name(sec.submissions_url(cik))
        record(index, json.dumps(submissions(cik, THREE)).encode())
        if tier in download:
            for k in filings.issuer_ten_ks(cik, raw)[: 2 if cik == skip else 3]:
                url = f"https://www.sec.gov/{filings.zip_path(cik, k.accession)}"
                record(raw / "2026-12-16" / f"cik{cik}" / sec.file_name(url), f"zip {k.accession}".encode())
    ranked, approvals = ranked_files(tmp_path, rows)
    defects = tmp_path / "defects.csv"
    defects.write_text(",".join(admit.DEFECT_FIELDS) + "\n")
    (tmp_path / "reviews.csv").write_text(",".join(admit.REVIEW_FIELDS) + "\n")
    return ranked, approvals, raw, defects


def fake_gate(monkeypatch, outcomes: dict[int, str]) -> None:
    """qa_gate.judge replaced: pass, fail, review (passes, conflicting comparatives), taxonomy or refused (year 1)."""

    def judge(path, cache, manifest):
        accession = admit.accession_of(path)
        cik, yy = int(accession[:10]), accession[11:13]
        kind = outcomes.get(cik, "fail")
        year = qa_gate.Year(path, entry=kind, fiscal_year_end=date(2000 + int(yy), 12, 31))
        if kind in ("pass", "review") or (kind in ("taxonomy", "refused") and yy != "25"):
            year.status = "pass"
        elif kind == "taxonomy":
            year.blocking = [f"refused: x.htm: not read whole offline (1 load errors): {admit.TAXONOMY_MISSING}"]
        elif kind == "refused":
            year.blocking = ["refused: x.zip: hash differs from MANIFEST.json"]
        else:
            year.status, year.blocking = "blocked", ["missing_input balance_sheet us-gaap:Assets 2025-12-31 missing"]
        return year

    monkeypatch.setattr(admit.qa_gate, "judge", judge)
    monkeypatch.setattr(admit.qa_gate, "conflicts", lambda years: ["a conflict"] if years[0].entry == "review" else [])
    monkeypatch.setattr(admit.qa_gate, "conflict_records", fake_conflicts)


RECAST = Decimal("90")


def fake_conflicts(years, label, recast=RECAST):
    """A review issuer's two conflicts: a total its latest 10-K recast, and a balance moved by one."""
    if years[0].entry != "review":
        return []
    new, old = label(years[0]), label(years[1])
    return [
        (
            "us-gaap:Revenues",
            date(2024, 1, 1),
            date(2024, 12, 31),
            "iso4217:USD",
            {recast: [new], Decimal("100.0"): sorted([old, label(years[2])])},
        ),
        ("us-gaap:OtherLiabilities", None, date(2024, 12, 31), "iso4217:USD", {Decimal(5): [new], Decimal(6): [old]}),
    ]


def read_table(path: Path) -> list[dict[str, str]]:
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def run_gate(tmp_path, ranked, approvals, raw, defects, *extra):
    return cli.main(["universe", "gate", "--ranked", str(ranked), "--approvals", str(approvals), "--raw", str(raw),
                     "--defects", str(defects), "--cache", str(tmp_path / "cache"), "--manifest",
                     str(tmp_path / "tax.json"), "--reviews", str(tmp_path / "reviews.csv"), *extra])  # fmt: skip


@pytest.fixture
def no_taxonomy_check(monkeypatch, tmp_path):
    (tmp_path / "tax.json").write_text("{}")
    monkeypatch.setattr(cli.xbrl_taxonomy, "verify", lambda cache, manifest: [])


def test_the_gate_releases_reserves_while_fewer_than_20_count(tmp_path, monkeypatch, capsys, no_taxonomy_check):
    admitted = {100000 + p: "pass" for p in range(1, 19)}  # 18 of the primary 30
    fake_gate(monkeypatch, admitted)
    world = gate_world(tmp_path, admitted, set())
    assert run_gate(tmp_path, *world) == 2
    assert "primary: zips not all downloaded" in capsys.readouterr().out
    world = gate_world(tmp_path, admitted, {"primary"}, skip=100017)  # one zip of one issuer missing
    assert run_gate(tmp_path, *world) == 2
    assert "primary: zips not all downloaded" in capsys.readouterr().out
    world = gate_world(tmp_path, admitted, {"primary"})
    out_csv = tmp_path / "round1.csv"
    seen = []
    monkeypatch.setattr("aegis.runrecord.code_version", lambda: seen.append(out_csv.exists()) or {"state": "clean"})
    assert run_gate(tmp_path, *world, "--write", str(out_csv)) == 2
    out = capsys.readouterr().out
    assert "18 of 30 released issuers admitted; fewer than 20 count (18 admitted): release reserve 1" in out
    assert "--tier reserve-1" in out
    table = read_table(out_csv)
    assert len(table) == 30 and [r["verdict"] for r in table].count("admitted") == 18
    assert {r["counted"] for r in table} == {"no"} and table[20]["first_blocking"].startswith("missing_input")
    assert table[0]["passing_years"] == "2023-12-31 2024-12-31 2025-12-31"
    record = json.loads((tmp_path / "round1.manifest.json").read_text())
    assert record["ranked"]["sha256"] == hashlib.sha256(world[0].read_bytes()).hexdigest()
    assert record["outcome"]["status"] == "download" and record["outcome"]["tier"] == "reserve 1"
    zips = record["issuers"][0]["zips"]
    assert [z["accession"] for z in zips] == [f"0000100001-{y}-000001" for y in ("25", "24", "23")]
    assert zips[0]["sha256"] == hashlib.sha256(b"zip 0000100001-25-000001").hexdigest()
    assert set(record) >= {"approvals", "defects", "taxonomy_manifest", "code"}
    assert record["code"] == {"state": "clean"} and seen == [False]  # taken before the table was written
    admitted |= {100031: "pass", 100032: "pass"}
    fake_gate(monkeypatch, admitted)
    world = gate_world(tmp_path, admitted, {"primary", "reserve 1"})
    assert run_gate(tmp_path, *world, "--write", str(out_csv)) == 0
    assert "20 of 40 released issuers admitted; 20 admitted issuers count: G4's universe condition is met" in (
        capsys.readouterr().out
    )
    assert [r["counted"] for r in read_table(out_csv)].count("yes") == 20


def test_the_one_third_cap_decides_release_not_the_raw_count(tmp_path, monkeypatch, no_taxonomy_check):
    admitted = {100000 + p: "pass" for p in range(1, 21)}  # 20 admitted, 7 of them in group A
    groups = {100000 + p: "A agriculture" for p in range(1, 8)} | {100000 + p: GROUPS5[p % 4 + 1] for p in range(8, 31)}
    fake_gate(monkeypatch, admitted)
    world = gate_world(tmp_path, admitted, {"primary"}, groups)
    ranked = filings.read_ranked(world[0])
    outcome = admit.judge(ranked, world[2], tmp_path, tmp_path)
    assert len(outcome.admitted) == 20 and outcome.counted == []
    assert outcome.status == "download" and outcome.tier == "reserve 1"


def test_review_taxonomy_refusal_and_defects(tmp_path, monkeypatch, no_taxonomy_check):
    outcomes = {100001: "pass", 100002: "review", 100003: "taxonomy"}
    fake_gate(monkeypatch, outcomes)
    ranked, _approvals, raw, defects = gate_world(tmp_path, outcomes, {"primary"})
    places = filings.read_ranked(ranked)
    outcome = admit.judge(places, raw, tmp_path, tmp_path)
    verdicts = {int(j.place["cik"]): j.verdict for j in outcome.judged}
    assert verdicts[100001] == "admitted" and verdicts[100002] == "review" and verdicts[100003] == "fail"
    assert outcome.status == "taxonomy" and outcome.tier == "primary" and len(outcome.admitted) == 1
    outcomes[100003] = "refused"
    fake_gate(monkeypatch, outcomes)
    outcome = admit.judge(places, raw, tmp_path, tmp_path)
    assert outcome.status == "paused" and "investigate" in outcome.message
    defects.write_text(defects.read_text() + "0000100004-25-000001,another filing,Claude,2026-12-15,D-139\n")
    assert admit.judge(places, raw, tmp_path, tmp_path, admit.read_defects(defects)).status == "paused"
    defects.write_text(defects.read_text() + "0000100003-25-000001,inline table differs,Claude,2026-12-15,D-139\n")
    outcome = admit.judge(places, raw, tmp_path, tmp_path, admit.read_defects(defects))
    assert outcome.status == "download" and outcome.tier == "reserve 1"
    j = next(j for j in outcome.judged if j.place["cik"] == "100003")
    assert j.verdict == "fail" and j.blocking[0] == "confirmed filing defect (D-139): inline table differs"
    assert admit.rows(outcome)[1]["verdict"] == "review"


def test_the_reserve_spent_below_20_fails_g4(tmp_path, monkeypatch, capsys, no_taxonomy_check):
    admitted = {100000 + p: "pass" for p in range(1, 71, 4)}  # 18 of 70
    fake_gate(monkeypatch, admitted)
    world = gate_world(tmp_path, admitted, {"primary", "reserve 1", "reserve 2", "reserve 3", "reserve 4"})
    assert run_gate(tmp_path, *world) == 2
    assert "18 of 70 released issuers admitted; the reserve is spent and fewer than 20 count" in capsys.readouterr().out


def test_defects_file_and_accessions_are_checked(tmp_path, monkeypatch, capsys, no_taxonomy_check):
    path = tmp_path / "d.csv"
    path.write_text("accession,reason\n")
    with pytest.raises(ValueError, match="header must be"):
        admit.read_defects(path)
    path.write_text(",".join(admit.DEFECT_FIELDS) + "\n0000100003-25-000001,why,,2026-12-15,D-139\n")
    with pytest.raises(ValueError, match="incomplete or malformed rows: 0000100003-25-000001"):
        admit.read_defects(path)
    path.write_text(",".join(admit.DEFECT_FIELDS) + "\n100003-25-1,why,Claude,2026-12-15,D-139\n")
    with pytest.raises(ValueError, match="malformed"):
        admit.read_defects(path)
    with pytest.raises(ValueError, match="no accession number"):
        admit.accession_of(Path("x.zip"))
    fake_gate(monkeypatch, {})
    ranked, approvals, raw, defects = gate_world(tmp_path, {}, {"primary"})
    ranked.write_text(ranked.read_text().replace("Co   100001", "Co   100099"))
    assert run_gate(tmp_path, ranked, approvals, raw, defects) == 1
    assert "is not the list Guohuan approved" in capsys.readouterr().err


def review_row(tmp_path, j, *, status="approved", conflicts=None, sha=None, keys=None, cik="100002"):
    """A review row for issuer `j`, with a package naming its conflict set's SHA-256 and conflict keys."""
    package = tmp_path / f"package_{cik}.md"
    package.write_text(f"set {sha or j.conflict_set_sha256}\n" + "\n".join(j.conflict_keys if keys is None else keys))
    decided = ["Guohuan", "2026-12-15", "D-146"] if status != "pending" else ["", "", ""]
    values = [cik, "Co", sha or j.conflict_set_sha256, str(conflicts or len(j.conflict_set)), "recast", str(package),
              "Claude", "2026-12-15", status, *decided]  # fmt: skip
    return dict(zip(admit.REVIEW_FIELDS, values, strict=True))


def write_reviews(path: Path, rows: list[dict[str, str]]) -> None:
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=admit.REVIEW_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def test_a_review_is_cleared_only_by_an_approved_package_for_its_exact_conflict_set(tmp_path, monkeypatch,
                                                                                    no_taxonomy_check):  # fmt: skip
    outcomes = {100000 + p: "pass" for p in range(1, 20)} | {100002: "review"}  # 18 pass + 1 review
    fake_gate(monkeypatch, outcomes)
    ranked, _approvals, raw, _defects = gate_world(tmp_path, outcomes, {"primary"})
    places = filings.read_ranked(ranked)
    held = admit.judge(places, raw, tmp_path, tmp_path)
    j = next(j for j in held.judged if j.place["cik"] == "100002")
    assert j.verdict == "review" and held.status == "download" and len(held.admitted) == 18
    assert [c["amounts"][0]["amount"] for c in j.conflict_set] == ["90", "5"]  # normalized: 100.0 is "100"
    assert j.conflict_set[0]["amounts"][1] == {"amount": "100", "filings": ["0000100002-23-000001",
                                                                            "0000100002-24-000001"]}  # fmt: skip
    assert j.conflict_keys == ["us-gaap:Revenues 2024-01-01..2024-12-31 iso4217:USD",
                               "us-gaap:OtherLiabilities 2024-12-31 iso4217:USD"]  # fmt: skip
    assert j.conflict_set_sha256 == hashlib.sha256(j.conflict_set_json.encode()).hexdigest()

    def run(*rows):
        return admit.judge(places, raw, tmp_path, tmp_path, reviews=list(rows))

    pending = run(review_row(tmp_path, j, status="pending"))
    assert len(pending.admitted) == 18 and pending.notes == []
    assert len(run(review_row(tmp_path, j, status="rejected")).admitted) == 18
    cleared = run(review_row(tmp_path, j))
    cj = next(x for x in cleared.judged if x.place["cik"] == "100002")
    assert cj.verdict == "cleared" and cj.clearance["decision"] == "D-146" and len(cleared.admitted) == 19
    assert admit.rows(cleared)[1]["verdict"] == "cleared"
    short = run(review_row(tmp_path, j, keys=j.conflict_keys[:1]))
    assert len(short.admitted) == 18
    assert "does not explain 1 conflicts, first us-gaap:OtherLiabilities 2024-12-31" in short.notes[0]
    unnamed = run(review_row(tmp_path, j, keys=j.conflict_keys) | {"package": str(tmp_path / "none.md")})
    assert len(unnamed.admitted) == 18 and "cannot be read" in unnamed.notes[0]
    (tmp_path / "other.md").write_text("\n".join(j.conflict_keys))
    nosha = run(review_row(tmp_path, j) | {"package": str(tmp_path / "other.md")})
    assert len(nosha.admitted) == 18 and "does not name the conflict set's SHA-256" in nosha.notes[0]
    miscount = run(review_row(tmp_path, j, conflicts=3))
    assert len(miscount.admitted) == 18 and "it counts 3 conflicts, the set has 2" in miscount.notes[0]
    stale = run(review_row(tmp_path, j, sha="0" * 64))
    assert len(stale.admitted) == 18 and "the evidence changed, so it does not count" in stale.notes[0]
    elsewhere = run(review_row(tmp_path, j), review_row(tmp_path, j, cik="100001"))
    assert len(elsewhere.admitted) == 19 and elsewhere.notes == [
        "CIK 100001: a approved review row, but the issuer is not held for review"]  # fmt: skip

    def recast_again(years, label):
        return fake_conflicts(years, label, recast=Decimal("91"))

    approved = review_row(tmp_path, j)
    monkeypatch.setattr(admit.qa_gate, "conflict_records", recast_again)  # one amount differs: a new conflict set
    moved = run(approved)
    assert len(moved.admitted) == 18 and "the evidence changed" in moved.notes[0]


def test_reviews_file_is_checked(tmp_path):
    path = tmp_path / "r.csv"
    path.write_text("cik,status\n")
    with pytest.raises(ValueError, match="header must be"):
        admit.read_reviews(path)
    values = ["797468", "Occidental", "a" * 64, "18", "recast", "p.md", "Claude", "2026-12-15", "pending", "", "", ""]
    good = dict(zip(admit.REVIEW_FIELDS, values, strict=True))
    write_reviews(path, [good])
    assert admit.read_reviews(path) == [good]
    for change, message in [({"conflict_set_sha256": "a" * 63}, "64 hex digits"), ({"conflicts": "x"}, "a count"),
                            ({"status": "ok"}, "status must be one of"), ({"package": ""}, "package"),
                            ({"approved_by": "Guohuan"}, "exactly when it is decided"),
                            ({"status": "approved", "approved_by": "Guohuan", "approved_on": "2026-12-15"},
                             "exactly when it is decided")]:  # fmt: skip
        write_reviews(path, [good | change])
        with pytest.raises(ValueError, match=message):
            admit.read_reviews(path)
    write_reviews(path, [good, good])
    with pytest.raises(ValueError, match="one row per issuer and conflict set"):
        admit.read_reviews(path)


def test_the_gate_command_reports_and_records_reviews(tmp_path, monkeypatch, capsys, no_taxonomy_check):
    outcomes = {100000 + p: "pass" for p in range(1, 21)} | {100002: "review"}  # 19 pass + 1 review
    fake_gate(monkeypatch, outcomes)
    monkeypatch.setattr("aegis.runrecord.code_version", lambda: {"state": "clean"})
    world = gate_world(tmp_path, outcomes, {"primary"})
    out_csv = tmp_path / "round.csv"
    assert run_gate(tmp_path, *world, "--write", str(out_csv)) == 2
    out = capsys.readouterr().out
    j = admit.judge(filings.read_ranked(world[0]), world[2], tmp_path, tmp_path).judged[1]
    assert f"review: CIK 100002 2 conflicts, set {j.conflict_set_sha256}: held for review" in out
    assert "19 of 30 released issuers admitted" in out
    record = json.loads((tmp_path / "round.manifest.json").read_text())
    assert record["reviews"]["sha256"] == hashlib.sha256((tmp_path / "reviews.csv").read_bytes()).hexdigest()
    assert record["issuers"][1]["conflict_set_sha256"] == j.conflict_set_sha256
    assert "conflict_set_sha256" not in record["issuers"][0]
    write_reviews(tmp_path / "reviews.csv", [review_row(tmp_path, j), review_row(tmp_path, j, cik="100003")])
    assert run_gate(tmp_path, *world, "--write", str(out_csv)) == 0
    out = capsys.readouterr().out
    assert "cleared by its approved review (D-146)" in out
    assert "note: CIK 100003: a approved review row, but the issuer is not held for review" in out
    assert "20 of 30 released issuers admitted; 20 admitted issuers count" in out
    assert [r["verdict"] for r in read_table(out_csv)].count("cleared") == 1
    (tmp_path / "reviews.csv").write_text("cik\n")
    assert run_gate(tmp_path, *world) == 1
    assert "refused:" in capsys.readouterr().err


def test_the_review_command_prints_and_writes_the_conflict_set(tmp_path, monkeypatch, capsys, no_taxonomy_check):
    outcomes = {100002: "review", 100001: "pass"}
    fake_gate(monkeypatch, outcomes)
    ranked, approvals, raw, defects = gate_world(tmp_path, outcomes, {"primary"})
    base = ["universe", "review", "--ranked", str(ranked), "--approvals", str(approvals), "--raw", str(raw),
            "--defects", str(defects), "--cache", str(tmp_path / "cache"),
            "--manifest", str(tmp_path / "tax.json")]  # fmt: skip
    out_json = tmp_path / "set.json"
    assert cli.main([*base, "--cik", "100002", "--write", str(out_json)]) == 0
    out = capsys.readouterr().out
    digest = hashlib.sha256(out_json.read_text().rstrip("\n").encode()).hexdigest()
    assert f"2 conflicts; conflict set SHA-256 {digest}" in out
    assert "us-gaap:Revenues 2024-01-01..2024-12-31 iso4217:USD: 90 in 0000100002-25-000001; 100 in" in out
    assert json.loads(out_json.read_text())[1]["total"] == "us-gaap:OtherLiabilities"
    assert cli.main([*base, "--cik", "100001"]) == 2
    assert "no conflicting comparatives" in capsys.readouterr().out
    assert cli.main([*base, "--cik", "999"]) == 1
    assert "CIK 999 is not on the approved list" in capsys.readouterr().err
    assert cli.main([*base, "--cik", "100040"]) == 1
    assert "its zips are not all downloaded" in capsys.readouterr().err


def test_judge_through_a_reserve_judges_it_even_when_the_count_is_met(tmp_path, monkeypatch, no_taxonomy_check):
    """The monitor's count applied again (Codex TTT4): once primary meets the count, a reserve released for the monitor
    must still be judged, so its issuers can restore the count after the monitor's exclusions."""
    passing = {100000 + p: "pass" for p in range(1, 22)} | {100031: "pass", 100032: "pass"}
    fake_gate(monkeypatch, passing)
    ranked, _approvals, raw, _defects = gate_world(tmp_path, passing, {"primary", "reserve 1"})
    places = filings.read_ranked(ranked)
    met = admit.judge(places, raw, tmp_path, tmp_path)
    assert met.status == "met" and {j.place["tier"] for j in met.judged} == {"primary"}
    through = admit.judge(places, raw, tmp_path, tmp_path, through="reserve 1")
    assert through.status == "met" and {j.place["tier"] for j in through.judged} == {"primary", "reserve 1"}
    assert len(through.admitted) == 23
    with pytest.raises(ValueError, match="unknown tier"):
        admit.judge(places, raw, tmp_path, tmp_path, through="reserve 9")
    held = gate_world(tmp_path / "held", passing, {"primary"})
    hold = admit.judge(filings.read_ranked(held[0]), held[2], tmp_path, tmp_path, through="reserve 1")
    assert hold.status == "download" and hold.tier == "reserve 1"  # a download hold still stops it

    from aegis.monitor import engine as me

    admitted = [j.ranked() for j in through.admitted]
    dropped = {100001, 100002}
    assert me.recount(admitted, dropped, ["primary", "reserve 1"]).status == "met"
    assert me.recount([r for r in admitted if r.tier == "primary"], dropped, ["primary"]).status == "release"


def test_gate_command_through_a_reserve_writes_it_into_the_round(tmp_path, monkeypatch, no_taxonomy_check):
    """`aegis universe gate --through` judges a reserve released for the monitor's recount and records the tier in the
    round's manifest; without it the record keeps rounds 1-5's layout (Codex AAZ; D-215)."""
    passing = {100000 + p: "pass" for p in range(1, 22)} | {100031: "pass", 100032: "pass"}
    fake_gate(monkeypatch, passing)
    ranked, approvals, raw, defects = gate_world(tmp_path, passing, {"primary", "reserve 1"})
    plain, through = tmp_path / "plain.csv", tmp_path / "through.csv"
    assert run_gate(tmp_path, ranked, approvals, raw, defects, "--write", str(plain)) == 0
    assert run_gate(tmp_path, ranked, approvals, raw, defects, "--through", "reserve 1", "--write", str(through)) == 0
    assert {r["tier"] for r in read_table(plain)} == {"primary"}
    assert {r["tier"] for r in read_table(through)} == {"primary", "reserve 1"}
    assert sum(r["verdict"] == "admitted" for r in read_table(through)) == 23
    assert "through" not in json.loads(plain.with_suffix(".manifest.json").read_text())
    record = json.loads(through.with_suffix(".manifest.json").read_text())
    assert record["through"] == "reserve 1" and record["outcome"]["judged"] == len(read_table(through))
    assert run_gate(tmp_path, ranked, approvals, raw, defects, "--through", "reserve 9") == cli.EXIT_NOT_FOUND
