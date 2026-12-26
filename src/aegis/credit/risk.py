"""The qualitative risk template (M3 increment 4, slice 4e; D-088).

A rubric of business and financial risk factors, each with anchors for a score of 1 (low risk), 3 and 5 (high
risk), and one scored assessment per company and date: a whole-number score, the reason, the evidence (an Aegis
command, a METHODOLOGY section or a filing) and who scored it. Point in time: an assessment dated after the cutoff is
never read. The output is labelled qualitative judgment, never a credit rating; family means are unweighted and only
summarize the scores.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from pathlib import Path

RUBRIC = Path("data/curated/risk_rubric.csv")
SCORES = Path("data/curated/risk_scores.csv")
RUBRIC_FIELDS = ("factor_id", "family", "factor", "score_1_low_risk", "score_3", "score_5_high_risk")
SCORE_FIELDS = ("cik", "as_of", "factor_id", "score", "reason", "evidence", "scored_by", "scored_in")
FAMILIES = ("business", "financial")
LABEL = "qualitative judgment, not a credit rating; 1 = low risk, 5 = high risk"


@dataclass(frozen=True)
class Factor:
    factor_id: str
    family: str
    factor: str
    anchors: tuple[str, str, str]  # scores 1, 3, 5


@dataclass(frozen=True)
class Score:
    cik: int
    as_of: date
    factor_id: str
    score: int
    reason: str
    evidence: str
    scored_by: str
    scored_in: str


@dataclass(frozen=True)
class Assessment:
    cik: int
    as_of: date
    rows: tuple[tuple[Factor, Score], ...]

    def mean(self, family: str) -> float:
        scores = [s.score for f, s in self.rows if f.family == family]
        return sum(scores) / len(scores)


def _whole(path: str | Path, r: dict) -> None:
    """Refuse a row with more or fewer fields than the header (an unquoted comma shifts every later column)."""
    if None in r or None in r.values():
        raise ValueError(f"{path}: line {list(r.values())[:3]} has the wrong number of fields; quote any comma")


def read_rubric(path: str | Path = RUBRIC) -> tuple[Factor, ...]:
    out, ids = [], set()
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != RUBRIC_FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(RUBRIC_FIELDS)}")
        for r in reader:
            _whole(path, r)
            f = Factor(r["factor_id"], r["family"], r["factor"],
                       (r["score_1_low_risk"], r["score_3"], r["score_5_high_risk"]))  # fmt: skip
            if not f.factor_id or f.factor_id in ids or f.family not in FAMILIES or not all((f.factor, *f.anchors)):
                raise ValueError(f"{path}: factor {f.factor_id or '(no id)'} needs a unique id, a family in "
                                 f"{FAMILIES}, a name and three anchors")  # fmt: skip
            ids.add(f.factor_id)
            out.append(f)
    return tuple(out)


def read_scores(path: str | Path = SCORES) -> tuple[Score, ...]:
    out = []
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != SCORE_FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(SCORE_FIELDS)}")
        for r in reader:
            _whole(path, r)
            if not r["score"].isdigit() or not 1 <= int(r["score"]) <= 5:
                raise ValueError(f"{path}: {r['factor_id']} on {r['as_of']}: the score must be a whole number 1-5")
            s = Score(int(r["cik"]), date.fromisoformat(r["as_of"]), r["factor_id"], int(r["score"]), r["reason"],
                      r["evidence"], r["scored_by"], r["scored_in"])  # fmt: skip
            if not all((s.reason, s.evidence, s.scored_by, s.scored_in)):
                raise ValueError(f"{path}: {s.factor_id} on {s.as_of} needs a reason, evidence, scorer and record")
            out.append(s)
    return tuple(out)


def assessment(cik: int, cutoff: date, rubric: tuple[Factor, ...], scores: tuple[Score, ...]) -> Assessment:
    """The latest assessment dated on or before the cutoff, refused unless it scores every factor exactly once."""
    dates = sorted({s.as_of for s in scores if s.cik == cik and s.as_of <= cutoff})
    if not dates:
        raise ValueError(f"no risk assessment for CIK {cik} dated on or before {cutoff}")
    mine = [s for s in scores if s.cik == cik and s.as_of == dates[-1]]
    by_id = {}
    for s in mine:
        if s.factor_id in by_id:
            raise ValueError(f"the {dates[-1]} assessment scores {s.factor_id} twice")
        by_id[s.factor_id] = s
    known = {f.factor_id for f in rubric}
    if set(by_id) != known:
        missing, extra = sorted(known - set(by_id)), sorted(set(by_id) - known)
        raise ValueError(f"the {dates[-1]} assessment does not match the rubric: missing {missing}, unknown {extra}")
    return Assessment(cik, dates[-1], tuple((f, by_id[f.factor_id]) for f in rubric))
