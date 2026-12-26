"""The executive presentation (M5 increment 4, slice 4a; D-177 AAE4, D-205 AAV): Markdown slides that quote only
approved deliverables, never the run log, so each figure has one source of truth (AAV1 A).

Each source is bound to its issuer, its deliverable kind and its approved manifest's SHA-256, and must pass its own
exact check; a swapped issuer, a swapped kind or an altered manifest is refused. A claim that a committee pack is or
is not final is checked against `aegis committee check`, so the deck cannot call an unsigned pack final (Fluor's
unsigned decline is stated, not quoted: D-199, L143). Every statement is labelled under the committee's rule, no
number is typed, every cited id exists, and a slide that quotes a simulated figure or one of M4's universe-wide
entries carries the simulation or the failed-G4 warning (AAV2). The stamp is derived from every source's figures,
so an earlier cutoff (the comps') cannot be left out.

Slice 4a builds and checks a deck from a spec; slice 4b fixes the real deck's spec and wires the command line.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from aegis.deliver import committee, core

KIND, FILE = "presentation", "presentation.md"
SLIDE = "\n\n---\n\n"  # slides are separated by a rule on its own line
SIMULATED = "simulated, no filing"
SIMULATION_WARNING = "SIMULATED"  # on every slide that quotes a simulated figure (D-165, D-183)
G4_WARNING = "G4 failed"  # on every slide that quotes one of M4's universe-wide entries (D-164)


@dataclass(frozen=True)
class Binding:
    """A source of the deck: an approved deliverable's folder, bound to its issuer, kind and manifest hash."""

    name: str
    cik: int
    kind: str
    folder: str
    manifest_sha256: str


@dataclass(frozen=True)
class Finality:
    """A claim the deck makes about a committee pack: final (signed and checking) or not."""

    cik: int
    pack: str
    final: bool


@dataclass(frozen=True)
class Spec:
    template: str
    sources: tuple[Binding, ...]
    packs: tuple[Finality, ...]


@dataclass(frozen=True)
class Built:
    text: str
    manifest: dict


def _sources(spec: Spec, as_of: str, verify: Callable[[Path], list[str]], root: Path, problems: list[str]
             ) -> tuple[dict[str, dict[str, str]], dict[str, dict], str]:  # fmt: skip
    """Each bound source's shown figures and manifest once it holds, and the latest source build date."""
    quotes: dict[str, dict[str, str]] = {}
    manifests: dict[str, dict] = {}
    floor = ""
    for b in spec.sources:
        if not re.fullmatch(r"[a-z]+", b.name) or b.name in quotes or b.name in manifests:
            problems.append(f"source {b.name!r}: a source's name is lower-case letters and used once")
            continue
        folder = Path(root) / b.folder
        try:
            raw = (folder / "manifest.json").read_bytes()
        except OSError as exc:
            problems.append(f"source {b.name}: no manifest: {exc}")
            continue
        if hashlib.sha256(raw).hexdigest() != b.manifest_sha256:
            problems.append(f"source {b.name}: its manifest is not the approved one the deck binds")
            continue
        m = json.loads(raw)
        if (m.get("kind"), m.get("cik"), m.get("as_of")) != (b.kind, b.cik, as_of):
            problems.append(f"source {b.name}: is a {m.get('kind')} for CIK {m.get('cik')} at {m.get('as_of')}, "
                            f"not a {b.kind} for CIK {b.cik} at {as_of}")  # fmt: skip
            continue
        found = verify(folder)
        if found:
            problems += [f"source {b.name}: {p}" for p in found]
            continue
        quotes[b.name] = {f["key"]: f["shown"] for f in m["figures"]}
        manifests[b.name] = m
        own = m.get("stamp")
        floor = max(floor, str(own.get("built", "")) if isinstance(own, dict) else "")
    return quotes, manifests, floor


def _figures(manifests: dict[str, dict]) -> dict[tuple[str, str], dict]:
    """Every figure of every source, by (source name, key)."""
    return {(n, f["key"]): f for n, m in manifests.items() for f in m["figures"]}


def _slides(spec: Spec, quotes: dict, figures: dict, ids: committee.Known) -> list[str]:
    """The template's own problems: quotes, typed numbers, labels, cited ids and each slide's warnings."""
    t = spec.template
    problems = []
    missing = sorted({f"{n}.{k}" for n, k in committee.QUOTE.findall(t) if k not in quotes.get(n, {})})
    if missing:
        problems.append(f"quotes {', '.join(missing)}, which no bound source that checks defines")
    if core.PLACEHOLDER.search(t):
        problems.append("a reference without its source's name; write {{name.key}}")
    typed = committee.stray(t)
    if typed:
        problems.append(f"types numbers outside quotes and references: {', '.join(typed)}")
    problems += committee.unknown_ids(t, ids)
    for i, slide in enumerate(t.split(SLIDE), 1):
        found = committee.statements(slide)
        if not found:
            problems.append(f"slide {i} states nothing")
        problems += [f"slide {i}: {p}" for n, s in enumerate(found, 1) for p in committee.statement_problems(n, s)]
        quoted = [figures[q] for q in committee.QUOTE.findall(slide) if q in figures]
        bases = {core.basis_of(f["command"], f.get("as_of", "")) for f in quoted}
        if SIMULATED in bases and SIMULATION_WARNING not in slide:
            problems.append(f"slide {i} quotes a simulated figure without the warning {SIMULATION_WARNING!r}")
        if any(f["command"] in core.UNIVERSE for f in quoted) and G4_WARNING not in slide:
            problems.append(f"slide {i} quotes an M4 universe entry without the warning {G4_WARNING!r}")
    return problems


def _finality(spec: Spec, check_pack: Callable[[Path], committee.Result], root: Path) -> list[str]:
    """Each finality claim against the pack's own check: no unsigned pack called final, no final one called unsigned."""
    problems = []
    for p in spec.packs:
        folder = Path(root) / p.pack
        try:
            record = json.loads((folder / committee.RECORD).read_text())
            result = check_pack(folder)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            problems.append(f"pack {p.pack}: no check: {exc}")
            continue
        if record.get("cik") != p.cik:
            problems.append(f"pack {p.pack}: is for CIK {record.get('cik')}, not CIK {p.cik}")
        elif result.problems:
            problems.append(f"pack {p.pack}: does not check ({len(result.problems)} problems)")
        elif result.final != p.final:
            problems.append(f"pack {p.pack}: the deck calls it {'final' if p.final else 'not final'}, but its check "
                            f"finds it {'final' if result.final else 'not final'}")  # fmt: skip
    return problems


def build(spec: Spec, as_of: str, verify: Callable[[Path], list[str]], ids: committee.Known,
          check_pack: Callable[[Path], committee.Result], built: str, root: Path = Path(".")) -> Built:  # fmt: skip
    """The deck: refused, with every problem, unless every source, claim and slide holds."""
    problems: list[str] = []
    quotes, manifests, floor = _sources(spec, as_of, verify, root, problems)
    figures = _figures(manifests)
    problems += _slides(spec, quotes, figures, ids) + _finality(spec, check_pack, root)
    if problems:
        raise ValueError("; ".join(problems))
    stamp = core.stamp_of(as_of, [(f["command"], f.get("as_of", manifests[n]["as_of"]))
                                  for (n, _), f in figures.items()], built)  # fmt: skip
    text = core.stamp_line(stamp) + "\n\n" + committee.render(spec.template, quotes)
    quoted = sorted(set(committee.QUOTE.findall(spec.template)))
    manifest = {
        "as_of": as_of, "allow_dirty": False, "entries": [], "floor": floor, "stamp": stamp,
        "sources": [asdict(b) for b in spec.sources], "packs": [asdict(p) for p in spec.packs],
        "figures": [{"key": f"{n}.{k}", "command": figures[(n, k)]["command"], "shown": quotes[n][k]}
                    for n, k in quoted],
        "template_sha256": hashlib.sha256(spec.template.encode()).hexdigest(),
        "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
    }  # fmt: skip
    return Built(text, manifest)


def check(manifest: dict, text: str, spec: Spec, verify: Callable[[Path], list[str]], ids: committee.Known,
          check_pack: Callable[[Path], committee.Result], root: Path = Path("."), today: str | None = None
          ) -> list[str]:  # fmt: skip
    """A built deck against its spec, rebuilt exactly from the bound sources, with its stamp and text."""
    problems = []
    if manifest.get("sources") != [asdict(b) for b in spec.sources]:
        problems.append("the manifest's sources are not the ones the spec binds")
    if manifest.get("packs") != [asdict(p) for p in spec.packs]:
        problems.append("the manifest's finality claims are not the spec's")
    if manifest.get("template_sha256") != hashlib.sha256(spec.template.encode()).hexdigest():
        problems.append("the manifest's template is not the spec's")
    stamp = manifest.get("stamp") if isinstance(manifest.get("stamp"), dict) else {}
    try:
        want = build(spec, manifest["as_of"], verify, ids, check_pack, str(stamp.get("built", "")), root)
    except (KeyError, ValueError) as exc:
        return [*problems, f"the deck does not build: {exc}"]
    problems += core.stamp_problems(manifest.get("stamp"), want.manifest["stamp"], want.manifest["floor"],
                                    today or core.today_utc())  # fmt: skip
    if text != want.text:
        problems.append("the text is not the spec rendered from the bound sources: "
                        + core.first_difference(want.text, text))  # fmt: skip
    if manifest.get("text_sha256") != hashlib.sha256(text.encode()).hexdigest():
        problems.append("the manifest's text hash is not the text's")
    if manifest.get("figures") != want.manifest["figures"]:
        problems.append("the manifest's figures are not the ones the deck quotes")
    return problems


# The M5 deck (slice 4b): the four approved deliverables it quotes and the three packs it speaks of (D-205).
CUTOFF = "2026-11-28"
SOURCES = (
    Binding("memo", 47111, "final-memo", "docs/deliverables/hsy/2026-11-28/final_credit_memo",
            "8fade02b907d427f72119c3a0bd0e78536b51b7a891ff824fa2f4862ba5df893"),
    Binding("valuation", 47111, "final-valuation", "docs/deliverables/hsy/2026-11-28/final_valuation_report",
            "db7869e0c45d9565579c00c6c97ed172f35f5a60fa7e53453cff18def2ffc511"),
    Binding("apple", 320193, "final-case-study", "docs/deliverables/aapl/2026-11-28/final_case_study",
            "ec0d509b3bd861358cdb5e2748a1019f2274010541cc154c2142a6344398ec73"),
    Binding("fluor", 1124198, "case-study", "docs/deliverables/flr/2026-11-28/case_study",
            "922667d041b170313d858d986d818bd465d3de65765c775d4c61159751ef3506"),
)  # fmt: skip
PACKS = (
    Finality(47111, "docs/committee/hsy/2026-11-28", True),
    Finality(320193, "docs/committee/aapl/2026-11-28", True),
    Finality(1124198, "docs/committee/flr/2026-11-28", False),
)
TEMPLATE = SLIDE.join((
    """# Aegis Finance: the M5 committee decisions

**Fact.** Three issuers went to the AI-assisted committee at the cutoff {{memo.cutoff}}: Hershey at full depth, and
Fluor and Apple at the depth M4 built (D-177, D-194).

**Fact.** Every figure in this deck is quoted from a deliverable Guohuan approved, and each committee pack is signed
by Guohuan alone or not at all (D-182, D-205).

**Fact.** Not investment advice and not a credit rating; every exposure is simulated, not a real position (D-116,
D-165).""",
    """# The decisions

- **Fact.** Hershey: `{{memo.decision_outcome}}`, signed by {{memo.decision_by}} on {{memo.decision_on}} (D-191,
  D-193).
- **Fact.** Apple: `{{apple.decision_outcome}}`, signed by {{apple.decision_by}} on {{apple.decision_on}} (D-203,
  D-204).
- **Fact.** Fluor: the validator opposed, so the outcome is a decline; the equity analyst withheld, so the pack is
  unsigned and not final, and there is no Fluor final (D-199, L143).""",
    """# Hershey: credit

**Fact.** At the test date {{memo.test_date}}, the Section 5.03 ratio is {{memo.cov_ratio}}, and pre-tax income could
fall by {{memo.cov_decline}} before it reached the minimum of not less than 2.0 to 1.0 (D-067).

**Fact.** Debt is {{memo.debt_ebitda}} EBITDA and net debt {{memo.net_debt_ebitda}}; EBITDA covers net interest
{{memo.ebitda_interest}} (D-068, D-073).

**Fact.** The undrawn revolver, {{memo.lad_headroom}} $m, exceeds the principal due in {{memo.bucket2_label}},
{{memo.bucket2}} $m (D-122).

**Fact.** In the downside case, which failed its validation and is review evidence only, the first funding gap is
{{memo.down_gap}} $m, at {{memo.down_gap_at}} (D-006, D-081).

**Judgment.** Hershey's credit is strong on every validated measure; its open question is the refinancing after the
revolver expires on {{memo.lad_expiry}}.""",
    """# Hershey: value

**Fact.** The base DCF value is {{valuation.per_share}} a share at {{valuation.val_date}}, at a WACC of
{{valuation.wacc}} and terminal growth of {{valuation.g}}; the terminal value is {{valuation.tv_share}} of
enterprise value (D-095, D-097).

**Fact.** On {{valuation.price_date}} the close was {{valuation.close}}, against a base value at that date of
{{valuation.base_at_price}} (D-099, D-101).

**Judgment.** The market prices Hershey a little above the base value, not at the discount that would signal
distress.""",
    """# Hershey: the simulated hold

**Fact.** SIMULATED, not a real position: the committee approved holding a bond of
{{memo.quote_exposure_bd_funded}} $m, fully funded, in the {{memo.quote_exposure_bd_bucket}} bucket, a standalone
hold case outside the M4 book (D-183, D-191).

**Judgment.** The holding falls due before the revolver expires, so the refinancing question lies beyond it.""",
    """# Apple: approved with conditions

**Fact.** G4 failed, so this is a case at M4's depth, not a gate result. Apple is off the watchlist: net debt is
{{apple.ratio_value}} EBITDA, EBITDA {{apple.ebitda_value}} $m and the funding need after dividends
{{apple.need_value}} $m, a surplus (D-153, D-164, D-200).

**Fact.** SIMULATED, not a real position: one revolver of {{apple.rv_commitment}} $m, of which {{apple.rv_funded}} $m
is funded, in the {{apple.rv_bucket}} bucket (D-165).

**Fact.** The hold is capped at that commitment and comes back to the committee at the next 10-K, with documented
interest expense, which the filing's lines did not show (D-202, D-204).""",
    """# Fluor: declined, and blocked

**Fact.** G4 failed, so this is a case at M4's depth, not a gate result. Fluor is on the watchlist because
{{fluor.watch_why}}: EBITDA was {{fluor.ebitda_value}} $m and interest cover {{fluor.cover_value}} (D-164, D-197).

**Fact.** SIMULATED, not a real position: three facilities, {{fluor.total_funded}} $m funded and
{{fluor.total_undrawn}} $m undrawn (D-165).

**Fact.** The validator opposed, which forces a decline; the equity analyst withheld for want of a valuation, so the
pack is unsigned and not final (D-199, L143).

**Judgment.** The process did what it should: thin evidence on a weak issuer produced a decline and a block, not an
approval.""",
    """# What this deck cannot say

- **Fact.** G4 failed: too few issuers were eligible, so M4's book and watchlist are not gate results (D-164).
- **Fact.** Every exposure is simulated, unrelated to the issuer's size or credit (L128).
- **Fact.** Hershey's downside case failed its validation and is review evidence only (D-006, D-081).
- **Fact.** Labels are checked for form, not for truth (L133).
- **Fact.** Fluor's pack reopens only with a Fluor valuation at the cutoff (L143).
- **Fact.** The warnings in this deck are checked as fixed markers (L144).
""",
))  # fmt: skip
M5 = Spec(TEMPLATE, SOURCES, PACKS)
