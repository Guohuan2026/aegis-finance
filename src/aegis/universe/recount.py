"""Design v2's one recount (terms, items 8-10; D-226, Codex BAF3).

The recount may be logged once, so nothing may spend it on a wrong or partial result. One process holds a lock; the
run log must be the project's own (it holds v1's last recount, unchanged); the judging must repeat the committed gate
round; and the caller shows a count only after it is in the log. Once it is logged, the same command shows that entry.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
from collections.abc import Iterator
from pathlib import Path

from aegis import runlog, runrecord
from aegis.universe import admit

# D-216: route 1's final recount, which only the project's run log holds: its entry id and its result's SHA-256
V1_RECOUNT = "7fa309a3ca5d0075a22b0da7bb23451ab24f5a5d2c4e41e8e24addd466dc2f3d"
V1_RESULT = "0c367d9d4fa78219fb209dd3bcf6ec38eb53e32324b9625170782aed5257d6fa"


@contextlib.contextmanager
def only_one(log: Path | None) -> Iterator[None]:
    """Hold design v2's lock over the project's own run log; ValueError when it is another file or in use. The three
    outputs rebuilt on the recount take the same lock (`aegis.universe.rebuild`)."""
    if log is None or Path(log).resolve() != (runrecord.ROOT / runlog.LOG).resolve():
        raise ValueError(f"design v2 is logged in the project's own run log: give --log {runlog.LOG}")
    if not Path(log).is_file():
        raise ValueError(f"{log} is missing; design v2 needs the project's own run log")
    with open(Path(log).resolve().with_name("design_v2_recount.lock"), "a") as fh:  # one lock for every name of the log
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("another design v2 run is using the run log") from None
        if runlog.evidence_of(V1_RECOUNT, log)["result_sha256"] != V1_RESULT:  # refused in a new or edited log
            raise ValueError(f"{log}: v1's last recount is not the one recorded in D-216")
        yield


def logged(log: Path) -> dict | None:
    """The logged v2 recount, every line of the log checked first; None when there is none."""
    found = [e for e in runlog.verified(log)
             if e.get("command") == "monitor watchlist" and e.get("result", {}).get("design") == "v2"]  # fmt: skip
    if len(found) > 1:
        raise ValueError(f"{len(found)} design v2 recounts are logged; there may be only one")
    return runlog.evidence_of(found[0]["entry_id"], log) if found else None


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _same(then: dict, now: dict) -> bool:
    """The same judging of one issuer; only a clearance given after the gate round may differ, never one taken back."""
    return now == then or (then["verdict"] == "review" and now == then | {"verdict": "cleared"})


def round_problems(record: dict, outcome: admit.Outcome, pairs: list[tuple[int, int]], inputs: dict[str, Path]) -> list:
    """Why this judging does not repeat the committed gate round: another design, a stopped or dirty round, another
    input file, a removed pair, or an issuer whose filings, years, conflicts or verdict differ."""
    out = []
    if record.get("design") != "v2" or record.get("outcome", {}).get("status") not in ("met", "spent"):
        return ["the gate round's record is not a finished design v2 round"]
    if record["code"]["state"] != "clean":
        out.append("the gate round did not run from a clean commit")
    out += [f"{name} is not the file the gate round read" for name, path in inputs.items()
            if record[name]["sha256"] != _sha256(path)]  # fmt: skip
    if gone := {tuple(p) for p in record["groups"]["pairs"]} - set(pairs):
        out.append(f"pairs removed from the register since the gate round: {sorted(gone)}")
    then, now = record["issuers"], admit.issuer_records(outcome)
    differ = [str(a["cik"]) for a, b in zip(then, now, strict=False) if not _same(a, b)]
    if differ or len(then) != len(now):
        out.append(f"issuers judged differently from the gate round: {', '.join(differ[:5]) or 'their number'}")
    return out
