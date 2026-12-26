"""The universe gate (M4 slice 3e; D-131 GGG1, D-139): the frozen issuer gate over every released issuer, the
issuers that count toward G4, and what happens next.

The primary 30 are released first. A reserve batch of ten is released, in rank order, only while fewer than 20 of
the released issuers count (`rank.counted`, the one-third cap per group applied). A tier is judged only once every
zip of its issuers is downloaded, each issuer from its latest three 10-Ks usable by the cutoff
(`filings.issuer_ten_ks`). A year that cannot be read pauses its tier (Codex III3, amended): a missing taxonomy file,
a hash failure or any other refusal is investigated first; only a filing defect confirmed in
`data/curated/universe_defects.csv` makes it a failed year. An issuer in review (three passing years, conflicting
comparatives) is not admitted while it is held; it is admitted ("cleared") only when Guohuan has approved, in
`data/curated/universe_reviews.csv`, a reconciliation of exactly its current conflict set, identified by a SHA-256 of
every conflicting total, period, unit, amount and filing (Codex JJJ). Every run recomputes from the raw zips; the
written table and its manifest are a record of the round, never read back (III4, amended).
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from aegis.ingest import sec
from aegis.qa import gate as qa_gate
from aegis.universe import filings, pool, rank
from aegis.universe.groups import read as read_groups

TIER_ORDER = ["primary", *[f"reserve {n}" for n in range(1, rank.RESERVE_BATCHES + 1)]]
TIERS_OF = {"v1": TIER_ORDER, "v2": [*TIER_ORDER, "extension 1"]}  # v2: judged whole, no early stop (D-221)
TAXONOMY_MISSING = "Could not load file from local filesystem"
DEFECTS = Path("data/curated/universe_defects.csv")
DEFECT_FIELDS = ["accession", "reason", "confirmed_by", "confirmed_on", "decision"]
REVIEWS = Path("data/curated/universe_reviews.csv")
REVIEW_FIELDS = ["cik", "name", "conflict_set_sha256", "conflicts", "reason", "package", "prepared_by", "prepared_on",
                 "status", "approved_by", "approved_on", "decision"]  # fmt: skip
REVIEW_STATUSES = {"pending", "approved", "rejected"}
SHA256 = re.compile(r"[0-9a-f]{64}")
ACCESSION_IN_NAME = re.compile(r"__(\d{10}-\d{2}-\d{6})-xbrl\.zip$")
FIELDS = ["position", "tier", "cik", "name", "sic_group", "verdict", "passing_years", "blocking_inputs",
          "first_blocking", "counted"]  # fmt: skip


@dataclass
class Judged:
    place: dict[str, str]
    issuer: qa_gate.Issuer
    clearance: dict[str, str] | None = None  # the approved review row matching its current conflict set

    @property
    def verdict(self) -> str:
        if self.issuer.status == "review":
            return "cleared" if self.clearance else "review"
        return {"pass": "admitted"}.get(self.issuer.status, "fail")

    @property
    def conflict_set(self) -> list[dict]:
        """The conflicts with filings named by accession, in a fixed form (Codex JJJ2, amended)."""
        records = qa_gate.conflict_records(self.issuer.years, lambda y: accession_of(y.zip))
        return [{"total": t, "start": str(s) if s else None, "end": str(e), "unit": unit,
                 "amounts": [{"amount": format(v.normalize(), "f"), "filings": f} for v, f in amounts.items()]}
                for t, s, e, unit, amounts in records]  # fmt: skip

    @property
    def conflict_set_json(self) -> str:
        """The canonical text whose SHA-256 identifies the conflict set."""
        return json.dumps(self.conflict_set, sort_keys=True, separators=(",", ":"))

    @property
    def conflict_set_sha256(self) -> str:
        return hashlib.sha256(self.conflict_set_json.encode()).hexdigest()

    @property
    def conflict_keys(self) -> list[str]:
        """One key per conflict, `total period unit`: each must appear in the reconciliation package (JJJ3)."""
        return [
            f"{c['total']} {c['start'] + '..' if c['start'] else ''}{c['end']} {c['unit']}" for c in self.conflict_set
        ]

    @property
    def blocking(self) -> list[str]:
        return [b for y in sorted(self.issuer.years, key=lambda y: str(y.fiscal_year_end)) for b in y.blocking]

    @property
    def waits_on_taxonomy(self) -> bool:
        return any(y.status == "refused" and TAXONOMY_MISSING in " ".join(y.blocking) for y in self.issuer.years)

    @property
    def refused(self) -> bool:
        return any(y.status == "refused" for y in self.issuer.years)

    def ranked(self) -> rank.Ranked:
        r = self.place
        candidate = rank.Candidate(int(r["cik"]), r["name"], group=r["sic_group"])
        return rank.Ranked(int(r["position"]), r["tier"], candidate)


@dataclass
class Outcome:
    judged: list[Judged]
    counted: list[rank.Ranked]
    status: str  # met, download, taxonomy, paused, spent
    tier: str  # the tier the next step concerns ("" when met or spent)
    notes: list[str] = field(default_factory=list)  # review rows that do not match their issuer's conflicts
    design: str = "v1"

    @property
    def admitted(self) -> list[Judged]:
        return [j for j in self.judged if j.verdict in ("admitted", "cleared")]

    @property
    def message(self) -> str:
        if self.status == "met" and self.design == "v2":
            return (f"all {len(self.judged)} issuers judged; {len(self.counted)} admitted issuers count before the "
                    "monitor's input QA and the one-business rule: the logged monitor recount decides")  # fmt: skip
        if self.status == "met":
            return f"{len(self.counted)} admitted issuers count: G4's universe condition is met"
        if self.status == "spent" and self.design == "v2":
            return (f"all {len(self.judged)} issuers judged and fewer than 20 count ({len(self.admitted)} admitted): "
                    "G4 stays failed under amended design v2, and the search ends")  # fmt: skip
        if self.status == "spent":
            return f"the reserve is spent and fewer than 20 count ({len(self.admitted)} admitted): G4 fails"
        if self.status == "taxonomy":
            return f"{self.tier}: some years need taxonomy files not in the snapshot; fetch them, then judge again"
        if self.status == "paused":
            return (f"{self.tier}: some years could not be read; investigate, and record any confirmed filing defect "
                    f"in {DEFECTS}, then judge again")  # fmt: skip
        flag = self.tier.replace(" ", "-")
        if self.design == "v2":
            return f"{self.tier}: zips not all downloaded; its plan: aegis universe xbrl-plan --tier {flag}"
        if self.tier == "primary":
            return f"primary: zips not all downloaded; download them (aegis universe xbrl-plan --tier {flag})"
        return (f"fewer than 20 count ({len(self.admitted)} admitted): release {self.tier}, write its plan "
                f"(aegis universe xbrl-plan --tier {flag}) and download it once Guohuan approves")  # fmt: skip


def read_defects(path: Path = DEFECTS) -> dict[str, dict[str, str]]:
    """Confirmed filing defects by accession: a refused year of one of these filings is a failed year (III3)."""
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != DEFECT_FIELDS:
            raise ValueError(f"{path}: header must be {','.join(DEFECT_FIELDS)}")
        rows = list(reader)

    def complete(r: dict[str, str]) -> bool:
        return bool(filings.ACCESSION.fullmatch(r["accession"]) and all(r[f] for f in DEFECT_FIELDS))

    if bad := [r["accession"] for r in rows if not complete(r)]:
        raise ValueError(f"{path}: incomplete or malformed rows: {', '.join(bad)}")
    return {r["accession"]: r for r in rows}


def read_reviews(path: Path = REVIEWS) -> list[dict[str, str]]:
    """Review clearances (Codex JJJ): one row per reconciliation package; only `approved` rows clear an issuer."""
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != REVIEW_FIELDS:
            raise ValueError(f"{path}: header must be {','.join(REVIEW_FIELDS)}")
        rows = list(reader)
    for n, r in enumerate(rows, 2):
        where = f"{path} line {n}"
        if not (r["cik"].isdigit() and SHA256.fullmatch(r["conflict_set_sha256"]) and r["conflicts"].isdigit()):
            raise ValueError(f"{where}: cik, conflict_set_sha256 (64 hex digits) and conflicts (a count) are required")
        if r["status"] not in REVIEW_STATUSES:
            raise ValueError(f"{where}: status must be one of {', '.join(sorted(REVIEW_STATUSES))}")
        if not all(r[f] for f in ("name", "reason", "package", "prepared_by", "prepared_on")):
            raise ValueError(f"{where}: name, reason, package, prepared_by and prepared_on are required")
        decided = [r[f] for f in ("approved_by", "approved_on", "decision")]
        if any(decided) if r["status"] == "pending" else not all(decided):
            raise ValueError(f"{where}: approved_by, approved_on and decision are filled exactly when it is decided")
    keys = [(r["cik"], r["conflict_set_sha256"]) for r in rows]
    if len(set(keys)) != len(keys):
        raise ValueError(f"{path}: one row per issuer and conflict set")
    return rows


def _package_problem(j: Judged, row: dict[str, str]) -> str:
    """Why a review row matching the conflict set cannot clear it: its count, or a package that does not name the
    set's SHA-256 and every conflict (JJJ2, JJJ3). Empty when it can."""
    if int(row["conflicts"]) != len(j.conflict_set):
        return f"it counts {row['conflicts']} conflicts, the set has {len(j.conflict_set)}"
    try:
        text = Path(row["package"]).read_text()
    except OSError:
        return f"its package {row['package']} cannot be read"
    if j.conflict_set_sha256 not in text:
        return f"its package {row['package']} does not name the conflict set's SHA-256"
    if missing := [k for k in j.conflict_keys if k not in text]:
        return f"its package {row['package']} does not explain {len(missing)} conflicts, first {missing[0]}"
    return ""


def _clear(j: Judged, reviews: list[dict[str, str]], notes: list[str]) -> None:
    mine = [r for r in reviews if int(r["cik"]) == int(j.place["cik"])]
    if j.issuer.status != "review":
        notes.extend(f"CIK {r['cik']}: a {r['status']} review row, but the issuer is not held for review"
                     for r in mine)  # fmt: skip
        return
    mine = [r for r in reviews if int(r["cik"]) == int(j.place["cik"])]
    digest = j.conflict_set_sha256
    for r in mine:
        if r["conflict_set_sha256"] == digest and (problem := _package_problem(j, r)):
            notes.append(f"CIK {r['cik']}: the {r['status']} review row does not count: {problem}")
        elif r["conflict_set_sha256"] == digest and r["status"] == "approved":
            j.clearance = r
        elif r["conflict_set_sha256"] != digest:
            notes.append(f"CIK {r['cik']}: the {r['status']} review row is for conflict set "
                         f"{r['conflict_set_sha256'][:12]}, not the current {digest[:12]}; the evidence changed, "
                         "so it does not count")  # fmt: skip


def accession_of(zip_path: Path) -> str:
    m = ACCESSION_IN_NAME.search(zip_path.name)
    if not m:
        raise ValueError(f"{zip_path.name}: no accession number in the file name")
    return m.group(1)


def _apply_defects(years: list[qa_gate.Year], defects: dict[str, dict[str, str]]) -> None:
    for y in years:
        if y.status == "refused" and (d := defects.get(accession_of(y.zip))):
            y.status = "blocked"
            y.blocking = [f"confirmed filing defect ({d['decision']}): {d['reason']}", *y.blocking]


def zips_of(place: dict[str, str], raw_sec: Path) -> list[Path] | None:
    """An issuer's three planned zips in the raw snapshots (newest copy of each); None if any is not downloaded."""
    cik = int(place["cik"])
    names = [sec.file_name(f"https://www.sec.gov/{filings.zip_path(cik, k.accession)}")
             for k in filings.issuer_ten_ks(cik, raw_sec)]  # fmt: skip
    paths = [pool._newest(raw_sec, n) for n in names]
    return None if any(p is None for p in paths) else paths


def judge_one(place: dict[str, str], zips: list[Path], cache: Path, manifest: Path,
              defects: dict[str, dict[str, str]]) -> Judged:  # fmt: skip
    """One issuer through the frozen issuer gate, with confirmed defects applied (no review clearance yet)."""
    years = [qa_gate.judge(z, cache, manifest) for z in zips]
    _apply_defects(years, defects)
    return Judged(place, qa_gate.Issuer(f"cik{place['cik']}", years, qa_gate.conflicts(years)))


def require_design(ranked: list[dict[str, str]], design: str) -> None:
    """The list fills its design exactly: every place, its tier by the rule, each CIK once (BAD7)."""
    total = rank.DESIGNS[design]
    if len(ranked) != total:
        raise ValueError(f"design {design} needs {total} places; the list has {len(ranked)}")
    if bad := [r["position"] for r in ranked if r["tier"] != rank._tier(int(r["position"]))]:
        raise ValueError(f"places whose tier is not the rule's: {', '.join(bad)}")
    if len({int(r["cik"]) for r in ranked}) != total:
        raise ValueError("a CIK is listed twice")


def require_all_judged(outcome: Outcome, ranked: list[dict[str, str]]) -> None:
    """A design v2 result stands only when exactly the listed CIKs were judged, once each (BAD7)."""
    judged, listed = [int(j.place["cik"]) for j in outcome.judged], [int(r["cik"]) for r in ranked]
    if judged != listed:
        raise ValueError(f"{len(judged)} issuers judged, not exactly the {len(listed)} on the approved list")


def undecided(outcome: Outcome, reviews: list[dict[str, str]]) -> list[str]:
    """Held issuers neither cleared nor rejected for their current conflict set. Either decision needs a package that
    covers the set (Codex BAF3). Design v2 needs every outcome written down before the monitor count (BAD4)."""
    held = [j for j in outcome.judged if j.issuer.status == "review" and j.clearance is None]
    rejected = lambda j: any(r["status"] == "rejected" and int(r["cik"]) == int(j.place["cik"])  # noqa: E731
                             and r["conflict_set_sha256"] == j.conflict_set_sha256
                             and not _package_problem(j, r) for r in reviews)  # fmt: skip
    return [j.place["cik"] for j in held if not rejected(j)]


def judge(ranked: list[dict[str, str]], raw_sec: Path, cache: Path, manifest: Path,
          defects: dict[str, dict[str, str]] | None = None, log=lambda _: None,
          reviews: list[dict[str, str]] | None = None, through: str | None = None,
          design: str = "v1") -> Outcome:  # fmt: skip
    """Release and judge tier by tier (GGG1), stopping at the first step that needs Guohuan or a download. With
    `through`, tiers are judged up to that one even when the count is already met (the monitor's count applied again
    after a reserve was released for it; Codex TTT4); download and taxonomy holds still stop it. Design v2 judges its
    whole list, whatever the count on the way (D-221)."""
    order = TIERS_OF[design]
    if design == "v2":
        if through is not None:
            raise ValueError("design v2 always judges every tier; --through belongs to v1")
        require_design(ranked, design)
        through = order[-1]
    if through is not None and through not in order:
        raise ValueError(f"unknown tier {through!r}")
    defects, reviews, notes = defects or {}, reviews or [], []
    judged: list[Judged] = []
    counted: list[rank.Ranked] = []
    for tier in order:
        places = [r for r in ranked if r["tier"] == tier]
        if not places:
            break
        found = {r["cik"]: zips_of(r, raw_sec) for r in places}
        if any(z is None for z in found.values()):
            return Outcome(judged, [], "download", tier, notes, design)
        for r in places:
            log(f"{tier}: judging {r['position']}. {' '.join(r['name'].split())}")
            judged.append(judge_one(r, found[r["cik"]], cache, manifest, defects))
            _clear(judged[-1], reviews, notes)
        if any(j.waits_on_taxonomy for j in judged if j.place["tier"] == tier):
            return Outcome(judged, [], "taxonomy", tier, notes, design)
        if any(j.refused for j in judged if j.place["tier"] == tier):
            return Outcome(judged, [], "paused", tier, notes, design)
        counted = rank.counted([j.ranked() for j in judged if j.verdict in ("admitted", "cleared")])
        if counted and (through is None or order.index(tier) >= order.index(through)):
            return Outcome(judged, counted, "met", "", notes, design)
    if counted:  # `through` named a tier beyond the ranked list
        return Outcome(judged, counted, "met", "", notes, design)
    return Outcome(judged, [], "spent", "", notes, design)


def rows(outcome: Outcome) -> list[dict[str, str]]:
    """The table: one row per released, judged issuer."""
    counted = {r.candidate.cik for r in outcome.counted}
    out = []
    for j in outcome.judged:
        p, blocking = j.place, j.blocking
        out.append({"position": p["position"], "tier": p["tier"], "cik": p["cik"], "name": " ".join(p["name"].split()),
                    "sic_group": p["sic_group"], "verdict": j.verdict,
                    "passing_years": " ".join(str(d) for d in j.issuer.passing_years),
                    "blocking_inputs": str(len(blocking)), "first_blocking": blocking[0] if blocking else "",
                    "counted": "yes" if int(p["cik"]) in counted else "no"})  # fmt: skip
    return out


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def issuer_records(outcome: Outcome) -> list[dict]:
    """Each judged issuer as a round's manifest records it."""
    return [{"position": int(j.place["position"]), "cik": int(j.place["cik"]), "verdict": j.verdict,
             **({"conflict_set_sha256": j.conflict_set_sha256} if j.issuer.conflicts else {}),
             "zips": [{"path": y.zip.as_posix(), "accession": accession_of(y.zip), "sha256": _sha256(y.zip),
                       "status": y.status} for y in j.issuer.years]} for j in outcome.judged]  # fmt: skip


def round_manifest(outcome: Outcome, *, ranked: Path, approvals: Path, defects: Path, taxonomy_manifest: Path,
                   code: dict, reviews: Path | None = None, through: str | None = None,
                   groups: Path | None = None) -> dict:  # fmt: skip
    """What the round was judged from (III4, amended): the list, its approval, the defects file, the taxonomy
    manifest, the code version and every zip with its accession and SHA-256."""
    return {
        "ranked": {"path": ranked.as_posix(), "sha256": _sha256(ranked)},
        "approvals": {"path": approvals.as_posix(), "sha256": _sha256(approvals)},
        "defects": {"path": defects.as_posix(), "sha256": _sha256(defects)},
        "taxonomy_manifest": {"path": taxonomy_manifest.as_posix(), "sha256": _sha256(taxonomy_manifest)},
        **({"reviews": {"path": reviews.as_posix(), "sha256": _sha256(reviews)}} if reviews else {}),
        "code": code,
        **({"through": through} if through else {}),  # only when named, so rounds 1-5 keep their layout (D-215)
        **({"design": outcome.design} if outcome.design != "v1" else {}),
        **({"groups": {"path": groups.as_posix(), "sha256": _sha256(groups), "pairs": read_groups(groups)}}
           if groups else {}),
        "outcome": {"status": outcome.status, "tier": outcome.tier, "judged": len(outcome.judged),
                    "admitted": len(outcome.admitted), "counted": len(outcome.counted), "message": outcome.message},
        "issuers": issuer_records(outcome),
    }  # fmt: skip
