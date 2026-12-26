"""The stress report: the approved stress demo, stamped and labelled (M5 slice 5a; D-209, D-210, Codex AAW2, AAX1).

G5 asks that every report be stamped and that its facts, assumptions and judgments be told apart. The stress demo
Guohuan approved (D-122) is neither, and three signed Hershey opinions quote it. It cannot become a final of the signed
pack: it pins liquidity headroom 9eada2f929db, the memo f9a40e24073f, and a final quotes one entry per command and
cutoff (L138). So this is a report of its own, outside the committee's finals: the demo's template with labelled edits
(applied and undone exactly, as the finals' are), built only from the entries the approved draft's manifest pins, that
manifest bound by its SHA-256. The approved draft stays as it is.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from aegis.deliver import committee, core, final, stress

KIND, FILE = "stress-report", "stress_report.md"
DRAFT = "docs/deliverables/hsy/2026-11-28/stress_demo"  # the approved stress demo (D-122)
DRAFT_SHA256 = "22ce410af28c73f9da6448d5f242e4d4a4b74c81f87a8bc055d6cb0cc2399f96"

OPENING = """\
**Fact.** The stress report: the stress demo Guohuan approved (D-122), stamped and with every statement labelled,
every figure read from the run log entry that draft pins and listed under Sources (D-210). Modelled estimates: not a
forecast, not a compliance conclusion, not investment advice, not a credit rating, and not approved by any regulator.

**Fact.** The base is the {{basis}} (D-083)."""

CLOSING = """\
## The committee

**Fact.** Three signed opinions of the Hershey committee pack quote the approved stress demo, the source of this
report's figures (D-189, D-191).

**Fact.** The demo pins a later liquidity headroom entry than the memo; the two show the same value for every figure
the memo quotes, and only the demo's entry carries the change-from-base figures (L138, D-210).

**Fact.** Modelled estimates only. Not investment advice and not a credit rating (D-116).
"""

EDITS: tuple[tuple[str, str], ...] = (  # the approved demo's text, then the report's (applied in order)
    ("# DRAFT: stress demo, The Hershey Company", "# Stress report, The Hershey Company"),
    (final._span(stress.TEMPLATE, "**Draft for Guohuan's review", "\n\n## What is shown"), OPENING),
    ("The verified base run beside the downside", "**Fact.** The verified base run beside the downside"),
    ("- **Unvalidated:** a set whose", "- **Fact.** Unvalidated: a set whose"),
    ("- **Shortfall:** a funding gap", "- **Fact.** Shortfall: a funding gap"),
    ("quarterly bridges hold.\n", "quarterly bridges hold (D-083).\n"),
    ("## The measures\n\n",
     "## The measures\n\n**Assumption.** Each scenario's measures, modelled on its own assumption set; only the base\n"
     "is validated (D-006, D-084):\n\n"),
    ("Each scenario less the base.", "**Fact.** Each scenario less the base."),
    ("## Where each falls\n\n", "## Where each falls\n\n**Fact.** Where each measure falls, as logged (D-083):\n\n"),
    ("- Liquidity is cash plus", "- **Assumption.** Liquidity is cash plus"),
    ("not a forecast of default.\n", "not a forecast of default (D-083).\n"),
    ("- DSCR is gross, before refinancing.", "- **Judgment.** DSCR is gross, before refinancing."),
    ("- Only the base is validated.", "- **Fact.** Only the base is validated."),
    ("*Draft. Modelled estimates only. Not investment advice.*\n", CLOSING),
)  # fmt: skip
TEMPLATE = final.apply(stress.TEMPLATE, EDITS)
FIGS = stress.FIGS


def _draft(root: Path) -> tuple[dict, dict[tuple[str, str], str]]:
    """The approved draft's manifest, bound by its hash, and the entry it pins for each command and cutoff."""
    raw = (Path(root) / DRAFT / "manifest.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != DRAFT_SHA256:
        raise ValueError(f"the stress demo's manifest in {DRAFT} is not the approved one ({DRAFT_SHA256[:12]})")
    draft = json.loads(raw)
    if draft.get("kind") != "stress":
        raise ValueError(f"{DRAFT} holds a {draft.get('kind')!r}, not the stress demo")
    pinned: dict[tuple[str, str], str] = {}
    for u in draft["figures"]:
        pair = (u["command"], u.get("as_of", draft["as_of"]))
        if pinned.setdefault(pair, u["entry_id"]) != u["entry_id"]:
            raise ValueError(f"the stress demo pins two entries for {pair[0]} at {pair[1]}")
    return draft, pinned


def build(log: str | Path, ids: committee.Known, root: Path = Path("."), built: str | None = None) -> core.Built:
    """The stress report, from exactly the entries the approved demo pins; its labels checked before it is built."""
    problems = final.label_problems(TEMPLATE, ids)
    if problems:
        raise ValueError(f"a statement breaks the label rule: {problems[0]}")
    draft, pinned = _draft(root)
    out = core.build(TEMPLATE, FIGS, log, draft["cik"], draft["as_of"], False, built, pinned=pinned)
    return core.Built(out.text, {**out.manifest, "draft": DRAFT, "draft_manifest_sha256": DRAFT_SHA256})


def check(manifest: dict, text: str, log: str | Path, ids: committee.Known, root: Path = Path("."),
          today: str | None = None) -> list[str]:  # fmt: skip
    """Every way the report can disagree with the approved demo, the label rule, its log and its template."""
    try:
        draft, pinned = _draft(root)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        return [f"the report's draft does not hold: {exc}"]
    problems = [f"the manifest's {k} is {manifest.get(k)!r}, not {v!r}"
                for k, v in (("draft", DRAFT), ("draft_manifest_sha256", DRAFT_SHA256), ("cik", draft["cik"]),
                             ("as_of", draft["as_of"]), ("allow_dirty", False)) if manifest.get(k) != v]  # fmt: skip
    for u in manifest.get("figures", []):
        want = pinned.get((u.get("command"), u.get("as_of", draft["as_of"])))
        if u.get("entry_id") != want:
            problems.append(f"{u.get('key')}: entry {str(u.get('entry_id'))[:12]} is not "
                            f"{str(want)[:12]}, the one the approved demo pins")  # fmt: skip
    return problems + final.label_problems(TEMPLATE, ids) + core.check(manifest, text, TEMPLATE, FIGS, log, today)
