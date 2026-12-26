"""The final credit memo and valuation report (M5 slices 2a-iii-a and 2a-iii-b; D-181, D-184, D-185; Codex AAI5,
AAK4, AAL and AAM).

A final is built from a signed committee pack, never from the latest runs, and its build and its check both prove
the chain (Codex AAL1): the pack checks and is final; its approval is for the pack as it is now; exactly one usable
"committee decision" entry is logged for that pack's hash, its inputs are the pack's record and approval as they are
now, and its result is the decision `committee.decision_of` reads from them; the source the record pins as "memo",
by its manifest's SHA-256, is a credit memo. Every figure of the approved M3 template is then read from the exact
entry that draft pins for its command and cutoff, and the decision's fixed fields (the outcome, the sign-off and each
member's stance) from the decision entry, so the decision is listed under Sources and enters the stamp, with the basis
"committee record, no filing" (Codex AAL2).

The final's template is the M3 template plus an explicit list of edits (`EDITS`, Codex AAL3): the draft-only title,
opening and closing replaced; a label at the start of every prose statement, with the decision that grounds a Fact
where the M3 text cites none; labelled captions for the modelled tables; and the decision's section, which says that
Guohuan's sign-off covers the decision on a simulated exposure, not a valuation. Reversing the edits gives the M3
template byte for byte. The decision's own text (its text; each condition, with the reservations it answers beside
their ids; the reservations when no condition answers them; the dissent) is written into the section by code from
the logged entry, each `{{ns.key}}` quote becoming a figure read from the entry its pinned source pins. So every
quoted figure is listed under Sources and enters the stamp, and it must show what its source showed the committee.
Every prose statement then passes the committee's label rule; tables are data, captioned where modelled.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from aegis import runlog
from aegis.deliver import case, committee, core, exposure, memo, stress, valuation
from aegis.deliver.core import Fig

KIND, FILE, SOURCE = "final-memo", "final_credit_memo.md", "memo"
DECISION = committee.DECISION_COMMAND
MARK = "{{>decision}}"  # where the decision's own text goes, written by code: not a placeholder
KINDS = {"memo": memo, "valuation": valuation, "stress": stress, "exposure": exposure}  # a source's kind: its figures
CHAIN = ("pack", "pack_sha256", "decision_entry", "draft", "draft_manifest_sha256")

DECISION_FIGS: tuple[Fig, ...] = (
    Fig("decision_outcome", DECISION, ("outcome",), "text", "the committee's decision"),
    Fig("decision_by", DECISION, ("approved_by",), "text", "the sign-off"),
    Fig("decision_pack", DECISION, ("pack_sha256",), "text", "the signed pack"),
    Fig("decision_on", DECISION, ("approved_on",), "date", "the sign-off"),
    *(Fig(f"stance_{r}", DECISION, ("stances", r), "text", "the committee's decision") for r in committee.ROLES),
)
FIGS = memo.FIGS + DECISION_FIGS  # the quoted figures are added per decision (`prepare`)


def _span(text: str, start: str, end: str) -> str:
    """The text from `start` up to `end`, both found once."""
    i = text.index(start)
    return text[i : text.index(end, i)]


OPENING = """\
**Fact.** The final memo: the draft Guohuan approved (D-122), every figure read from the run log entry that draft
pins and listed under Sources, with the decision of the AI-assisted committee on a simulated exposure (D-181, L136).
Not a credit rating, not investment advice, and not approved by any regulator. Data cutoff {{cutoff}}."""

HEAD = """\
## The committee's decision

**Fact.** The AI-assisted committee decided whether to hold the simulated exposure the pinned generator gives Hershey,
a standalone case outside the M4 book (D-181, L136). Its outcome is `{{decision_outcome}}`, and {{decision_by}} signed
off pack {{decision_pack}} on {{decision_on}} (D-182). The sign-off covers that decision on a simulated exposure only:
"""
TAIL = """

**Fact.** Each member's stance, as logged with the decision (D-182):

| Member | Stance |
|---|---|
| Credit officer | `{{stance_credit_officer}}` |
| Equity analyst | `{{stance_equity_analyst}}` |
| Treasury | `{{stance_treasury}}` |
| Validator | `{{stance_validator}}` |

{{>decision}}

"""


def section(scope: str, closing: str, head: str = HEAD) -> str:
    """The decision's section: what the sign-off covers (`scope`) and the closing line are each final's own."""
    return head + scope + TAIL + closing


SECTION = section("it endorses no valuation and makes nothing in this memo a credit rating.",
                  "**Fact.** Not investment advice and not a credit rating (D-116).\n")  # fmt: skip

EDITS: tuple[tuple[str, str], ...] = (  # the M3 template's text, then the final's; applied in order (Codex AAL3)
    ("# DRAFT: credit committee memo, The Hershey Company", "# Credit committee memo, The Hershey Company"),
    (_span(memo.TEMPLATE, "**Draft for Guohuan's review", "\n\n## The facility"), OPENING),
    ("Hershey's revolving credit facility commits", "**Fact.** Hershey's revolving credit facility commits"),
    ("at each fiscal quarter end.\n", "at each fiscal quarter end (D-065).\n"),
    ("At the latest approved test date,", "**Fact.** At the latest approved test date,"),
    ("Reported-debt measures only:", "**Fact.** Reported-debt measures only:"),
    ("From the {{lad_form}}", "**Fact.** From the {{lad_form}}"),
    ("**{{lad_headroom}}**\nundrawn.", "**{{lad_headroom}}**\nundrawn (D-072)."),
    ("Base case ({{q_label}}):", "**Assumption.** Base case ({{q_label}}):"),
    ("({{c_decline}} of pre-tax income).", "({{c_decline}} of pre-tax income; D-074)."),
    (_span(memo.TEMPLATE, "Refinanced notes at stressed coupons", "\n\n| Year"),
     "**Judgment.** The added coupon that would breach is far above any rate seen, so refinancing cost does not\n"
     "threaten the covenant in the base case.\n\n**Assumption.** Refinanced notes at stressed coupons (D-087):"),
    ("The downside case (D-006 validation:", "**Fact.** The downside case (D-006 validation:"),
    ("(slice 10d).\n",
     "(slice 10d).\n\n**Assumption.** The base and downside forecasts below each rest on their own assumption set;\n"
     "the downside is unvalidated (D-006, D-074):\n"),
    ("Claude's scored template dated", "**Judgment.** Claude's scored template dated"),
    ("- The covenant has wide headroom", "- **Judgment.** The covenant has wide headroom"),
    ("- The downside and stress sets fail", "- **Fact.** The downside and stress sets fail"),
    ("- Not covered:", "- **Fact.** Not covered:"),
    ("*Draft. Not investment advice. Not a credit rating.*\n", SECTION),
)  # fmt: skip


def apply(text: str, edits: tuple[tuple[str, str], ...] = EDITS) -> str:
    """The edits applied in order, each one's text found exactly once."""
    for old, new in edits:
        if text.count(old) != 1:
            raise ValueError(f"an edit's text occurs {text.count(old)} times, not once: {old[:40]!r}")
        text = text.replace(old, new)
    return text


def reverse(text: str, edits: tuple[tuple[str, str], ...] = EDITS) -> str:
    """The edits undone in reverse order, each one's result found exactly once: the M3 template again."""
    for old, new in reversed(edits):
        if text.count(new) != 1:
            raise ValueError(f"an edit's result occurs {text.count(new)} times, not once: {new[:40]!r}")
        text = text.replace(new, old)
    return text


TEMPLATE = apply(memo.TEMPLATE)

V_OPENING = """\
**Fact.** The final valuation report: the draft Guohuan approved (D-122), every figure read from the run log entry that
draft pins and listed under Sources, with the decision of the AI-assisted committee on a simulated exposure (D-181,
L136). Not a recommendation, not investment advice and not a price target. Data cutoff {{cutoff}}; valuation date
{{val_date}}. The closing prices shown were typed locally from a single source (H3, L101); a copy outside `outputs/`
needs H3 clearance."""

V_EDITS: tuple[tuple[str, str], ...] = (  # the M3 valuation template's text, then the final's (Codex AAL3, AAM)
    ("# DRAFT: valuation report, The Hershey Company", "# Valuation report, The Hershey Company"),
    (_span(valuation.TEMPLATE, "**Draft for Guohuan's review", "\n\n## Cost of capital"), V_OPENING),
    ("## Cost of capital\n\n| Input",
     "## Cost of capital\n\n**Assumption.** The cost of capital and its cited inputs (D-093, D-094):\n\n| Input"),
    ("Free cash flow to the firm from the verified base run, $m:",
     "**Assumption.** Free cash flow to the firm from the verified base run, $m (D-092, D-095):"),
    ("Terminal growth {{g}}", "**Assumption.** Terminal growth {{g}}"),
    ("the base run's EBITDA.", "the base run's EBITDA (D-095)."),
    ("## Bridge to value per share\n\n| Item",
     "## Bridge to value per share\n\n**Assumption.** The bridge from the modelled enterprise value to equity value "
     "(D-096):\n\n| Item"),
    ("Over {{shares}} shares:", "**Assumption.** Over {{shares}} shares:"),
    ("rolled to the cutoff.", "rolled to the cutoff (D-096)."),
    ("Value per share by {{wg_row_label}}", "**Assumption.** Value per share by {{wg_row_label}}"),
    ("terminal {{wg_col_label}} (columns):", "terminal {{wg_col_label}} (columns; D-097):"),
    ("Value per share by change in", "**Assumption.** Value per share by change in"),
    ("points in every forecast year:", "points in every forecast year (D-097):"),
    ("The close was {{close}} on {{price_date}}, against a base value of {{base_at_price}} rolled to that date.",
     "**Fact.** The close was {{close}} on {{price_date}} (D-099, L101).\n\n**Assumption.** The base value rolled "
     "to the price date is {{base_at_price}}."),  # the observed close apart from what it implies (Codex AAM1)
    ("no cited source (L101).", "no cited source (L101; D-101)."),
    ("At {{c_date}}, with the close", "**Fact.** At {{c_date}}, with the close"),
    ("{{c_pe}} earnings. Peer quartiles", "{{c_pe}} earnings (D-109).\n\n**Assumption.** Peer quartiles"),
    ("P / E has {{pe_usable}}", "**Judgment.** P / E has {{pe_usable}}"),
    ("- One base set, frozen", "- **Fact.** One base set, frozen"),
    ("- Inputs cited from one public source", "- **Fact.** Inputs cited from one public source"),
    ("- Closing prices come from one source", "- **Fact.** Closing prices come from one source"),
    ("- The roll to the price date", "- **Fact.** The roll to the price date"),
    ("*Draft. Not investment advice. Not a recommendation or a price target.*\n",
     section("it endorses no valuation, this one included, and makes nothing here a recommendation or a price target.",
             "**Fact.** Not investment advice. Not a recommendation or a price target (D-116).\n")),
)  # fmt: skip


@dataclass(frozen=True)
class Final:
    """One final: its kind, title and file; the record's source it rests on, named as the draft's kind unless
    `draft_kind` says otherwise, and the noun for that draft; its M3 template and edits; its template and figures
    (the quoted ones added per decision). A final whose draft's template depends on the issuer (the case study;
    D-196) is `resolve`d from that draft's manifest."""

    kind: str
    title: str
    file: str
    source: str
    noun: str
    m3: str
    edits: tuple[tuple[str, str], ...]
    template: str
    figs: tuple[Fig, ...]
    draft_kind: str = ""
    resolve: Callable[[dict], Final] | None = None


MEMO = Final(KIND, "final memo", FILE, SOURCE, "credit memo", memo.TEMPLATE, EDITS, TEMPLATE, FIGS)
VALUATION = Final("final-valuation", "final valuation report", "final_valuation_report.md", "valuation",
                  "valuation report", valuation.TEMPLATE, V_EDITS, apply(valuation.TEMPLATE, V_EDITS),
                  valuation.FIGS + DECISION_FIGS)  # fmt: skip

C_HEAD = """\
## The committee's decision

**Fact.** The AI-assisted committee decided whether to hold the simulated exposure the pinned generator gives this
issuer in the M4 book (D-165, D-194). Its outcome is `{{decision_outcome}}`, and {{decision_by}} signed off pack
{{decision_pack}} on {{decision_on}} (D-182). The sign-off covers that decision on a simulated exposure only:
"""
C_JUDGMENT = """\
**Judgment.** Whether to hold this simulated exposure is the committee's decision, which may withhold a view the data
cannot support (D-194).
"""


def c_edits(m3: str) -> tuple[tuple[str, str], ...]:
    """The case study's template, then the final's: the title, the opening's first words, and the closing judgment
    replaced by the decision's section (D-196)."""
    del m3  # the edits are the same for every issuer; the template they apply to is the issuer's
    return (
        ("# Case study, {{name}}", "# Final case study, {{name}}"),
        ("**Fact.** A case study at the depth M4 built:",
         "**Fact.** The final case study: the draft Guohuan approved, every figure read from the run log entry it\n"
         "pins, with the committee's decision (D-196). A case study at the depth M4 built:"),
        (C_JUDGMENT, section("it rates nothing, recommends nothing and endorses no position.",
                             "**Fact.** Not investment advice and not a credit rating (D-116).\n", C_HEAD)),
    )  # fmt: skip


def _case_final(draft: dict) -> Final:
    """The final case study of one issuer: its draft's template, fixed by the issuer's CIK, fiscal year end and
    facilities as its manifest records them (D-195), with the final's edits."""
    spec = case.Spec(draft["cik"], draft["fiscal_year_end"], tuple(draft["facilities"]))
    m3, figs = case.template_and_figs(spec)
    edits = c_edits(m3)
    return replace(CASE, m3=m3, edits=edits, template=apply(m3, edits), figs=figs + DECISION_FIGS, resolve=None)


CASE = Final("final-case-study", "final case study", "final_case_study.md", "case", "case study", "", (), "", (),
             draft_kind=case.KIND, resolve=_case_final)  # fmt: skip
FINALS = {f.kind: f for f in (MEMO, VALUATION, CASE)}


@dataclass(frozen=True)
class Plan:
    """What a final is built and checked from: its template with the decision's text, its figures, the entry pinned
    for each (command, cutoff), the chain its manifest records, and what each quote's source showed the committee."""

    template: str
    figs: tuple[Fig, ...]
    pinned: dict[tuple[str, str], str]
    cik: int
    cutoff: str
    chain: dict[str, str]
    seen: dict[str, str]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _role(role: str) -> str:
    return role.replace("_", " ")


def _pin(pinned: dict[tuple[str, str], str], pair: tuple[str, str], entry_id: str, whose: str) -> None:
    if pinned.setdefault(pair, entry_id) != entry_id:
        raise committee.Refused(f"{pair[0]} at {pair[1]}: {whose} pins entry {entry_id[:12]}, but entry "
                                f"{pinned[pair][:12]} is pinned already; a final quotes one entry per command and "
                                "cutoff")  # fmt: skip


def clause(text: str, lower: bool = False) -> str:
    """A record's sentence set inside a longer one: its own full stop dropped and, when `lower`, its first word in
    lower case unless that word is an acronym or a code (FY2028, CP); the words are otherwise the record's."""
    text = text.strip().removesuffix(".")
    first = text.split(" ", 1)[0]
    if lower and first[:1].isupper() and first[1:] == first[1:].lower() and first.isalpha():
        text = text[:1].lower() + text[1:]
    return text


def block(d: dict, q: Callable[[str], str]) -> str:
    """The decision's own text from its logged entry, each quote made a placeholder by `q` (Codex AAL2); a condition's
    test, pass criterion and answered reservations read as clauses of one sentence (D-192)."""
    said = {x["id"]: x for x in d["reservations"]}
    parts = [f"**Judgment.** {q(d['text'])}"]
    if d["conditions"]:
        items = []
        for c in d["conditions"]:
            answers = " and ".join(f"{i} (the {_role(said[i]['role'])}: {q(clause(said[i]['text']))})"
                                   for i in c["answers"])  # fmt: skip
            items.append(f"- **Judgment.** A condition: {q(c['text'])} Its test: {q(clause(c['test']))}. It passes "
                         f"when {q(clause(c['pass'], lower=True))}. It answers {answers}.")  # fmt: skip
        parts.append("\n".join(items))
    elif d["reservations"]:
        parts.append("\n".join(f"- **Judgment.** Reservation {x['id']} of the {_role(x['role'])}: {q(x['text'])}"
                               for x in d["reservations"]))  # fmt: skip
    if d["dissent"]:
        parts.append("\n".join(f"- **Fact.** The {_role(x['role'])} dissents, as logged with the decision (D-182): "
                               f"{q(x['reason'])}" for x in d["dissent"]))  # fmt: skip
    else:
        parts.append("**Fact.** No member dissents, as logged with the decision (D-182).")
    return "\n\n".join(parts)


def prepare(pack: Path, log: str | Path, verify: Callable[[Path], list[str]], ids: committee.Known,
            root: Path = Path("."), allow_dirty: bool = False, today: str | None = None,
            kind: Final = MEMO) -> Plan:  # fmt: skip
    """The chain from a signed pack to the final (Codex AAL1); `committee.Refused` names the first link that fails."""
    folder = Path(root) / pack
    result = committee.check(folder, verify, ids, root, log, today)
    if not result.final:
        why = (f"problems: {len(result.problems)}, the first: {result.problems[0]}" if result.problems
               else "; ".join(result.notes))  # fmt: skip
        raise committee.Refused(f"the pack is not final: {why}")
    record = json.loads((folder / committee.RECORD).read_text())
    approval = json.loads((folder / committee.APPROVAL).read_text())
    now = committee.pack_sha256(folder)
    if approval["pack_sha256"] != now:
        raise committee.Refused(f"the approval is for pack {approval['pack_sha256'][:12]}, but the pack is {now[:12]}")
    cik, cutoff = record["cik"], record["cutoff"]
    logged = [e for e in runlog.read_log(log) if e.get("event") == runlog.EVIDENCE and e.get("command") == DECISION
              and isinstance(e.get("result"), dict) and e["result"].get("pack_sha256") == now]  # fmt: skip
    if len(logged) != 1:
        raise committee.Refused(f"{len(logged)} decisions are logged for pack {now[:12]}, not one; `aegis committee "
                                "log` records a signed pack's decision once (D-182)")  # fmt: skip
    entry = runlog.result_of(logged[0]["entry_id"], log)
    eid = entry["entry_id"]
    why = core.unusable(entry, entry, cik, cutoff, allow_dirty)
    if why:
        raise committee.Refused(f"the logged decision {eid[:12]} {why}")
    hashes = {k: v.get("sha256") for k, v in entry.get("inputs", {}).items()}
    if hashes != {"record": _sha(folder / committee.RECORD), "approval": _sha(folder / committee.APPROVAL)}:
        raise committee.Refused(f"the logged decision {eid[:12]} was logged from another record or approval")
    if entry["result"] != committee.decision_of(record, approval):
        raise committee.Refused(f"the logged decision {eid[:12]} is not the signed pack's decision")
    manifests, folders = {}, {}
    for s in record["sources"]:
        raw = (Path(root) / s["folder"] / "manifest.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != s["manifest_sha256"]:
            raise committee.Refused(f"source {s['name']}: its manifest is not the one the record pins")
        manifests[s["name"]], folders[s["name"]] = json.loads(raw), s
    text, figs, pinned, seen = _plan(kind, manifests, entry["result"], cutoff, eid)
    chain = {"pack": str(pack), "pack_sha256": now, "decision_entry": eid, "draft": folders[kind.source]["folder"],
             "draft_manifest_sha256": folders[kind.source]["manifest_sha256"]}  # fmt: skip
    return Plan(text, tuple(figs), pinned, cik, cutoff, chain, seen)


def _plan(kind: Final, manifests: dict[str, dict], decision: dict, cutoff: str,
          eid: str | None = None) -> tuple[str, list[Fig], dict[tuple[str, str], str], dict[str, str]]:  # fmt: skip
    """A final's template with the decision's text, its figures, the entry pinned for each (command, cutoff) and what
    each quote's source showed: the draft's entries pinned first, then the decision's (when logged), then each quote's.
    Two entries for one command and cutoff are refused; the committee's check runs the same pins before the sign-off
    (`clashes`), so the build and the guard cannot drift (D-188, Codex AAO1)."""
    draft = manifests.get(kind.source)
    if draft is None or draft.get("kind") != (kind.draft_kind or kind.source):
        raise committee.Refused(f"the record pins no {kind.noun} as its source {kind.source!r}")
    if kind.resolve is not None:
        try:
            kind = kind.resolve(draft)
        except (KeyError, TypeError, ValueError) as exc:
            raise committee.Refused(f"the {kind.noun}'s manifest cannot fix its template: {exc!r}") from None
    pinned: dict[tuple[str, str], str] = {}
    for u in draft["figures"]:
        _pin(pinned, (u["command"], u.get("as_of", draft["as_of"])), u["entry_id"], "the approved draft")
    if eid is not None:
        _pin(pinned, (DECISION, cutoff), eid, "the decision")
    quotes: dict[tuple[str, str], str] = {}

    def q(text: str) -> str:
        def placeholder(m: re.Match) -> str:
            name = quotes.setdefault((m.group(1), m.group(2)), f"quote_{m.group(1)}_{m.group(2)}")
            return "{{" + name + "}}"

        return committee.QUOTE.sub(placeholder, text)

    text = block(decision, q)
    figs, seen = list(kind.figs), {}
    for (ns, key), name in sorted(quotes.items()):
        m = manifests.get(ns, {})
        shown = [u for u in m.get("figures", []) if u["key"] == key]
        own = [f for f in _figs_of(m) if f.key == key]
        if len(shown) != 1 or len(own) != 1:
            raise committee.Refused(f"the decision quotes {ns}.{key}, which no pinned source shows")
        (u,), (fig,) = shown, own
        figs.append(replace(fig, key=name))
        _pin(pinned, (u["command"], u.get("as_of", m["as_of"])), u["entry_id"], f"source {ns}")
        seen[name] = u["shown"]
    return kind.template.replace(MARK, text), figs, pinned, seen


def _figs_of(m: dict) -> tuple[Fig, ...]:
    """A source's figures by its kind; a case study's are fixed by its manifest (D-195)."""
    if m.get("kind") == case.KIND:
        try:
            return case.template_and_figs(case.Spec(m["cik"], m["fiscal_year_end"], tuple(m["facilities"])))[1]
        except (KeyError, TypeError, IndexError):
            return ()
    return getattr(KINDS.get(m.get("kind")), "FIGS", ())


def clashes(record: dict, manifests: dict[str, dict]) -> tuple[list[str], list[str]]:
    """The guard before the sign-off (D-186, D-188; Codex AAN2, AAO): for each final whose draft the record pins, the
    final's own pins run on the decision the record states, and any refusal, such as a quote whose entry clashes with
    one the final pins or with another quote's, is a problem, so a pack that checks can always be finalised (L138).
    Returns the problems and the finals the pack can produce."""
    problems, finals = [], []
    for kind in FINALS.values():
        draft = manifests.get(kind.source)
        if draft is None or draft.get("kind") != (kind.draft_kind or kind.source):
            continue
        finals.append(kind.kind)
        try:
            _plan(kind, manifests, committee.decision_body(record), record["cutoff"])
        except committee.Refused as exc:
            problems.append(f"{kind.kind}: {exc}")
    return problems, finals


def label_problems(template: str, ids: committee.Known) -> list[str]:
    """Every prose statement starts with one label and cites what its label needs; tables are data (G5)."""
    body = [s for s in committee.statements(template) if not s.startswith("|")]
    return [p for n, s in enumerate(body, 1) for p in committee.statement_problems(n, s)] + committee.unknown_ids(
        template, ids
    )


def build(pack: Path, log: str | Path, verify: Callable[[Path], list[str]], ids: committee.Known,
          root: Path = Path("."), allow_dirty: bool = False, built: str | None = None,
          today: str | None = None, kind: Final = MEMO) -> core.Built:  # fmt: skip
    """A final of a signed pack, from the entries its approved draft pins and its logged decision."""
    plan = prepare(pack, log, verify, ids, root, allow_dirty, today, kind)
    problems = label_problems(plan.template, ids)
    if problems:
        raise committee.Refused(f"a statement breaks the label rule: {problems[0]}")
    out = core.build(plan.template, plan.figs, log, plan.cik, plan.cutoff, allow_dirty, built, pinned=plan.pinned)
    return core.Built(out.text, {**out.manifest, **plan.chain, "kind": kind.kind})


def check(manifest: dict, text: str, log: str | Path, verify: Callable[[Path], list[str]], ids: committee.Known,
          root: Path = Path("."), today: str | None = None) -> list[str]:  # fmt: skip
    """Every way a final can disagree with its signed pack, its approved draft, its decision and the log."""
    kind = FINALS.get(manifest.get("kind", KIND))
    if kind is None:
        return [f"{manifest.get('kind')!r} is not a final"]
    try:
        plan = prepare(Path(manifest["pack"]), log, verify, ids, root, bool(manifest.get("allow_dirty")), today, kind)
    except (committee.Refused, OSError, KeyError, TypeError, ValueError) as exc:
        return [f"the final's chain does not hold: {exc}"]
    problems = [f"the manifest's {k} is {manifest.get(k)!r}, not {v!r}" for k, v in plan.chain.items()
                if manifest.get(k) != v]  # fmt: skip
    for u in manifest.get("figures", []):
        want = plan.pinned.get((u.get("command"), u.get("as_of", plan.cutoff)))
        if want is not None and u.get("entry_id") != want:
            problems.append(f"{u.get('key')}: entry {str(u.get('entry_id'))[:12]} is not {want[:12]}, the one the "
                            "signed pack pins")  # fmt: skip
        if u.get("key") in plan.seen and u.get("shown") != plan.seen[u["key"]]:
            problems.append(f"{u['key']}: shows {u.get('shown')}, but its source showed the committee "
                            f"{plan.seen[u['key']]}")  # fmt: skip
    return problems + label_problems(plan.template, ids) + core.check(manifest, text, plan.template, plan.figs, log,
                                                                       today)  # fmt: skip
