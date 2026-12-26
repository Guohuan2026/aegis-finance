"""The final credit memo (M5 slice 2a-iii-a; D-181, D-184, Codex AAI5, AAK4 and AAL), on a synthetic signed pack.
Every approval and decision here is synthetic, in a temporary folder."""

import hashlib
import itertools
import json
import re
import types
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from public_copy import needs_the_price_reports

from aegis import cli, runlog, runrecord
from aegis.deliver import committee, core, exposure, final, memo, stress, valuation

CUT, TODAY = "2026-11-28", "2026-12-17"
NAMES = {"memo": "credit_memo.md", "exposure": "exposure_note.md", "valuation": "valuation_report.md",
         "stress": "stress_demo.md"}  # fmt: skip
APPROVED_MEMO = Path("docs/deliverables/hsy/2026-11-28/credit_memo/manifest.json")
APPROVED_VALUATION = Path("docs/deliverables/hsy/2026-11-28/valuation_report/manifest.json")
OPINIONS = {
    "credit_officer": "**Fact.** Leverage is {{memo.debt_ebitda}}, the covenant at {{memo.cov_ratio}} (D-065).\n\n"
    "- **Judgment.** The simulated bond is small beside the facility.\n",
    "equity_analyst": "**Judgment.** Hold it while the funded total stays {{exposure.total_funded}} $m.\n",
    "treasury": "**Fact.** The hold case is simulated (D-183, L136).\n",
    "validator": "**Judgment.** The figures check; the opinions are argued, not proven (D-177).\n",
}
DECISION = {
    "outcome": "approve_with_conditions",
    "text": "Hold the simulated bond while leverage stays at {{memo.debt_ebitda}}.",
    "conditions": [
        {
            "text": "Recheck the hold case before any change.",
            "test": "`aegis portfolio hold --cik 47111 --as-of 2026-11-28`",
            "pass": "the funded total stays {{exposure.total_funded}} $m",
            "answers": ["E1"],
        }
    ],
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def put(node, path, value):
    """Make `path` lead to `value` in a nested result, keeping what a selector already fixed."""
    step, rest = path[0], path[1:]
    if isinstance(step, dict):
        hit = next((x for x in node if all(x.get(k) == v for k, v in step.items())), None)
        if hit is None:
            hit = dict(step)
            node.append(hit)
        put(hit, rest, value)
    elif isinstance(step, int):
        while len(node) <= step:
            node.append([] if rest and isinstance(rest[0], dict | int) else {})
        if rest:
            put(node[step], rest, value)
        else:
            node[step] = value
    elif rest:
        put(node.setdefault(step, [] if isinstance(rest[0], dict | int) else {}), rest, value)
    else:
        node.setdefault(step, value)


def results(figs, start=1):
    """A synthetic result per command and cutoff holding every figure, each number distinct."""
    n, out = itertools.count(start), {}
    fixed = {"date": lambda i: "2026-11-20", "year": lambda i: 2028, "count": lambda i: i, "flag": lambda i: True,
             "text": lambda i: f"t{i}", "$m from $": lambda i: f"{i}250000"}  # fmt: skip
    for f in figs:
        put(out.setdefault((f.command, f.as_of or CUT), {"exit": 0}), f.path,
            fixed.get(f.unit, lambda i: f"{i}.25")(next(n)))  # fmt: skip
    return out


def log_results(log, figs, when, start=1):
    return {c: runlog.evidence(c, 47111, date.fromisoformat(at), {}, {}, r, log=log, now=when)
            for (c, at), r in results(figs, start).items()}  # fmt: skip


def source(tmp, log, kind, module):
    built = core.build(module.TEMPLATE, module.FIGS, log, 47111, CUT, built="2026-12-15")
    folder = tmp / kind
    folder.mkdir()
    (folder / NAMES[kind]).write_text(built.text)
    manifest = {"kind": kind, "file": NAMES[kind], **built.manifest}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return folder


def write(pack, record, opinions):
    quotes = {s["name"]: {f["key"]: f["shown"] for f in json.loads((Path(s["folder"]) / "manifest.json").read_text())
                          ["figures"]} for s in record["sources"]}  # fmt: skip
    for r in record["roles"]:
        (pack / f"{r['role']}.src.md").write_text(opinions[r["role"]])
        shown = committee.render(opinions[r["role"]], quotes)
        (pack / f"{r['role']}.md").write_text(core.stamp_line(record["stamp"]) + "\n\n" + shown)
        r["sha256"] = sha(pack / f"{r['role']}.md")
    (pack / "record.json").write_text(json.dumps(record, indent=2) + "\n")


def make(tmp_path, monkeypatch, names=None, text=None, kinds=("memo", "exposure"), sign=True):
    """A synthetic pack on synthetic drafts of `kinds` (their sources named by `names`), signed unless `sign` is false,
    with no decision logged yet; a newer run of one memo command is logged after the drafts were built. A stress demo
    is built after its own newer liquidity headroom run, as the approved one was (L138)."""
    names = names or {k: k for k in kinds}

    def rename(s):
        return re.sub(r"\{\{(memo|exposure)\.", lambda m: "{{" + names[m.group(1)] + ".", s)

    monkeypatch.setattr(runrecord, "code_version", lambda: {"state": "clean", "commit": "a" * 40})
    monkeypatch.setattr(core, "today_utc", lambda: TODAY)
    log = tmp_path / "log.jsonl"
    modules = {"memo": memo, "exposure": exposure, "valuation": valuation, "stress": stress}
    log_results(log, sum((modules[k].FIGS for k in kinds), ()), datetime(2026, 12, 14, 10, 0, tzinfo=UTC))
    drafts = {}
    for k in kinds:
        if k == "stress":
            log_results(log, stress.FIGS, datetime(2026, 12, 14, 11, 0, tzinfo=UTC), start=500)
        drafts[k] = source(tmp_path, log, k, modules[k])
    newer = log_results(log, memo.FIGS, datetime(2026, 12, 16, 10, 0, tzinfo=UTC), start=900)["credit ltm"]
    pack = tmp_path / "pack"
    pack.mkdir()
    figures = [(f["command"], f.get("as_of", CUT)) for d in drafts.values()
               for f in json.loads((d / "manifest.json").read_text())["figures"]]  # fmt: skip
    decision = json.loads(rename(json.dumps(DECISION)))
    if text is not None:
        decision["text"] = text
    record = {
        "cik": 47111,
        "issuer": "The Hershey Company",
        "cutoff": CUT,
        "decision": decision,
        "sources": [{"name": names[k], "folder": str(d), "manifest_sha256": sha(d / "manifest.json")}
                    for k, d in drafts.items()],
        "roles": [{"role": r, "author": "Codex" if r == "validator" else "Claude", "stance": "support",
                   "conditions": []} for r in committee.ROLES],
        "dissent": [],
        "stamp": core.stamp_of(CUT, figures, "2026-12-16"),
    }  # fmt: skip
    record["roles"][1].update(stance="support_with_conditions", conditions=[
        {"id": "E1", "text": rename("Keep the funded total at {{exposure.total_funded}} $m."),
         "met": True}])  # fmt: skip
    write(pack, record, {k: rename(v) for k, v in OPINIONS.items()})
    ids = committee.known()
    verify = lambda f: cli._deliverable(f, log)[2]  # noqa: E731
    if sign:
        assert committee.check(pack, verify, ids, log=log, today=TODAY).problems == []
        assert committee.approve(pack, committee.pack_sha256(pack), verify, ids, log=log, today=TODAY) == []
    return types.SimpleNamespace(pack=pack, log=log, verify=verify, ids=ids, drafts=drafts, newer=newer)


@pytest.fixture
def signed(tmp_path, monkeypatch):
    return make(tmp_path, monkeypatch)


def decide(env, now=datetime(2026, 12, 17, 9, 0, tzinfo=UTC)):
    return committee.log_decision(env.pack, env.verify, env.ids, log=env.log, today=TODAY, now=now)


def build(env):
    return final.build(env.pack, env.log, env.verify, env.ids, built=TODAY, today=TODAY)


def test_the_final_template_is_the_m3_template_plus_listed_edits_reversed_byte_for_byte():
    approved = json.loads(APPROVED_MEMO.read_text())
    assert hashlib.sha256(memo.TEMPLATE.encode()).hexdigest() == approved["template_sha256"]  # M3 stays as approved
    assert final.reverse(final.TEMPLATE) == memo.TEMPLATE and final.apply(memo.TEMPLATE) == final.TEMPLATE
    assert core.stray_digits(final.TEMPLATE) == []
    assert "DRAFT" not in final.TEMPLATE and "Draft" not in final.TEMPLATE and final.MARK in final.TEMPLATE
    with pytest.raises(ValueError, match="occurs 0 times, not once"):
        final.apply(memo.TEMPLATE.replace("Reported-debt measures only:", "Reported debt only:"))
    with pytest.raises(ValueError, match="occurs 2 times, not once"):
        final.reverse(final.TEMPLATE + "- **Fact.** Not covered:")


def test_every_statement_is_labelled_and_modelled_tables_have_a_labelled_caption():
    sample = final.TEMPLATE.replace(final.MARK, "**Judgment.** Hold it.")
    assert final.label_problems(sample, committee.known()) == []
    statements = committee.statements(sample)
    for table in ("| Year |", "| Measure | Base | Downside |"):
        before = statements[next(i for i, s in enumerate(statements) if s.startswith(table)) - 1]
        assert before.startswith("**Assumption.**")
    words = " ".join(final.TEMPLATE.split())
    assert "The sign-off covers that decision on a simulated exposure only: it endorses no valuation" in words
    unlabelled = sample.replace("**Fact.** Reported-debt measures only:", "Reported-debt measures only:")
    assert final.label_problems(unlabelled, committee.known()) == [
        "statement 4 does not start with a label (Fact, Assumption or Judgment): 'Reported-debt measures only: the "
        "lease-a'"
    ]
    uncited = sample.replace("undrawn (D-072).", "undrawn.")
    assert final.label_problems(uncited, committee.known()) == ["statement 5 is a Fact that cites no decision or "
                                                                 "limitation"]  # fmt: skip


def test_the_final_quotes_the_entries_the_approved_draft_pins_and_the_logged_decision(signed):
    entry = decide(signed)
    built = build(signed)
    draft = json.loads((signed.drafts["memo"] / "manifest.json").read_text())
    pins = {f["key"]: f["entry_id"] for f in draft["figures"]}
    figures = {f["key"]: f for f in built.manifest["figures"]}
    assert all(figures[k]["entry_id"] == pins[k] for k in pins)  # never the newer run
    assert signed.newer not in {f["entry_id"] for f in built.manifest["figures"]}
    assert figures["decision_outcome"]["entry_id"] == entry and figures["stance_equity_analyst"]["shown"] == (
        "support_with_conditions"
    )
    shown = {f["key"]: f["shown"] for f in draft["figures"]}
    note = {f["key"]: f["shown"] for f in json.loads((signed.drafts["exposure"] / "manifest.json").read_text())
            ["figures"]}  # fmt: skip
    assert f"**Judgment.** Hold the simulated bond while leverage stays at {shown['debt_ebitda']}." in built.text
    assert (
        f"- **Judgment.** A condition: Recheck the hold case before any change. Its test: `aegis portfolio hold "
        f"--cik 47111 --as-of 2026-11-28`. It passes when the funded total stays {note['total_funded']} $m. It "
        f"answers E1 (the equity analyst: Keep the funded total at {note['total_funded']} $m)."
    ) in built.text
    assert "**Fact.** No member dissents, as logged with the decision (D-182)." in built.text
    assert built.manifest["stamp"]["basis"] == ["as_of:2026-11-28", "committee record, no filing",
                                                "simulated, no filing"]  # fmt: skip
    assert f"| committee decision | {CUT} | {entry[:12]} |" in built.text
    assert f"| credit ltm | {CUT} | {pins['debt_ebitda'][:12]} |" in built.text
    pack = committee.pack_sha256(signed.pack)
    assert {k: built.manifest[k] for k in final.CHAIN} == {
        "pack": str(signed.pack), "pack_sha256": pack, "decision_entry": entry, "draft": str(signed.drafts["memo"]),
        "draft_manifest_sha256": sha(signed.drafts["memo"] / "manifest.json")}  # fmt: skip
    assert f"signed off pack {pack} on {TODAY} (D-182)" in " ".join(built.text.split())
    assert final.check(built.manifest, built.text, signed.log, signed.verify, signed.ids, today=TODAY) == []


def test_a_final_needs_a_final_pack_and_its_decision_logged_once(signed):
    with pytest.raises(committee.Refused, match=r"^0 decisions are logged for pack [0-9a-f]{12}, not one"):
        build(signed)
    decide(signed)
    result = runlog.read_log(signed.log)[-1]["result"]
    inputs = {"record": signed.pack / "record.json", "approval": signed.pack / "approval.json"}
    runlog.evidence(committee.DECISION_COMMAND, 47111, date(2026, 11, 28), inputs, {}, result, log=signed.log)
    with pytest.raises(committee.Refused, match=r"^2 decisions are logged for pack"):
        build(signed)
    (signed.pack / "approval.json").unlink()
    with pytest.raises(committee.Refused, match=r"^the pack is not final: not final: Guohuan has not signed off"):
        build(signed)


@pytest.mark.parametrize(
    ("change", "refusal"),
    [
        ("outcome", "is not the signed pack's decision"),
        ("inputs", "was logged from another record or approval"),
        ("dirty", "was made from code that was not clean"),
        ("cutoff", "has cutoff 2026-11-27, not 2026-11-28"),
    ],
)
def test_the_logged_decision_must_be_the_signed_packs_own(signed, monkeypatch, tmp_path, change, refusal):
    record = json.loads((signed.pack / "record.json").read_text())
    approval = json.loads((signed.pack / "approval.json").read_text())
    result = committee.decision_of(record, approval)
    inputs = {"record": signed.pack / "record.json", "approval": signed.pack / "approval.json"}
    cutoff = date(2026, 11, 28)
    if change == "outcome":
        result["outcome"] = "approve"
    elif change == "inputs":
        other = tmp_path / "other.json"
        other.write_text("{}\n")
        inputs["record"] = other
    elif change == "dirty":
        monkeypatch.setattr(runrecord, "code_version", lambda: {"state": "dirty", "commit": "a" * 40})
    else:
        cutoff = date(2026, 11, 27)
    runlog.evidence(committee.DECISION_COMMAND, 47111, cutoff, inputs, {}, result, log=signed.log)
    with pytest.raises(committee.Refused, match=refusal):
        build(signed)


def test_the_check_catches_a_substituted_entry_a_swapped_value_and_a_broken_chain(signed):
    decide(signed)
    built = build(signed)
    check = lambda m, t: final.check(m, t, signed.log, signed.verify, signed.ids, today=TODAY)  # noqa: E731
    moved = json.loads(json.dumps(built.manifest))
    for f in moved["figures"]:
        if f["command"] == "credit ltm":
            f["entry_id"] = signed.newer
    assert any(p.startswith("debt_ebitda: entry ") and p.endswith("the one the signed pack pins")
               for p in check(moved, built.text))  # fmt: skip
    shown = {f["key"]: f["shown"] for f in built.manifest["figures"]}
    a, b = shown["debt_ebitda"], shown["net_debt_ebitda"]
    swapped = built.text.replace(f"| {a} |", "| @ |").replace(f"| {b} |", f"| {a} |").replace("| @ |", f"| {b} |")
    assert any("is not its template rendered from the log" in p for p in check(built.manifest, swapped))
    other = dict(built.manifest, decision_entry="f" * 64)
    assert check(other, built.text) == [f"the manifest's decision_entry is {'f' * 64!r}, not "
                                        f"{built.manifest['decision_entry']!r}"]  # fmt: skip
    fewer = committee.Known(signed.ids.decisions - {"182"}, signed.ids.limitations, signed.ids.sets)
    assert final.check(built.manifest, built.text, signed.log, signed.verify, fewer, today=TODAY) == [
        "cites D-182, which DECISIONS.md does not record"
    ]  # a cited decision the repository no longer records
    (signed.pack / "treasury.src.md").write_text(OPINIONS["treasury"] + "\n")
    (problem,) = check(built.manifest, built.text)
    assert problem.startswith("the final's chain does not hold: the pack is not final: problems: ")


def test_the_decision_section_shows_reservations_beside_ids_and_the_dissent():
    decline = {"text": "Do not hold it.", "conditions": [], "dissent": [{"role": "equity_analyst", "reason": "Thin."}],
               "reservations": [{"id": "E1", "role": "equity_analyst", "text": "The case is thin."}]}  # fmt: skip
    assert final.block(decline, str) == (
        "**Judgment.** Do not hold it.\n\n- **Judgment.** Reservation E1 of the equity analyst: The case is thin.\n\n"
        "- **Fact.** The equity analyst dissents, as logged with the decision (D-182): Thin."
    )
    assert final.label_problems(final.block(decline, str), committee.known()) == []


def test_pinned_entries_must_each_be_usable_for_their_command(signed):
    draft = json.loads((signed.drafts["memo"] / "manifest.json").read_text())
    pinned = {(f["command"], CUT): f["entry_id"] for f in draft["figures"]}
    built = core.build(memo.TEMPLATE, memo.FIGS, signed.log, 47111, CUT, built=TODAY, pinned=pinned)
    assert built.manifest["entries"] == [dict(x, as_of=CUT) for x in draft["entries"]]
    with pytest.raises(ValueError, match=r"^cutoff: no pinned entry for 'credit ltm' at 2026-11-28$"):
        core.build(memo.TEMPLATE, memo.FIGS, signed.log, 47111, CUT, pinned={
            k: v for k, v in pinned.items() if k[0] != "credit ltm"})  # fmt: skip
    wrong = {**pinned, ("credit ltm", CUT): pinned[("credit ladder", CUT)]}
    with pytest.raises(ValueError, match=r"is from 'credit ladder', not 'credit ltm'$"):
        core.build(memo.TEMPLATE, memo.FIGS, signed.log, 47111, CUT, pinned=wrong)
    foreign = runlog.evidence("credit ltm", 1, date(2026, 11, 28), {}, {}, {"exit": 0}, log=signed.log)  # CIK 1
    with pytest.raises(ValueError, match=r"is for CIK 1, not 47111$"):
        core.build(memo.TEMPLATE, memo.FIGS, signed.log, 47111, CUT, pinned={**pinned, ("credit ltm", CUT): foreign})
    with pytest.raises(committee.Refused, match=r"pins entry .*, but entry .* is pinned already"):
        final._pin(dict(pinned), ("credit ltm", CUT), signed.newer, "source memo")


def test_the_final_memo_builds_and_checks_through_the_command_line(signed, tmp_path, capsys):
    out_root = tmp_path / "out"
    argv = ["deliver", "final-memo", "--pack", str(signed.pack), "--log", str(signed.log), "--out-root", str(out_root)]
    assert cli.main(argv) == cli.EXIT_QA_FAILED
    assert capsys.readouterr().out.startswith("No final memo: 0 decisions are logged for pack ")
    entry = decide(signed)
    assert cli.main(argv) == 0
    (folder,) = out_root.iterdir()
    manifest = json.loads((folder / "manifest.json").read_text())
    assert (manifest["kind"], manifest["file"], manifest["decision_entry"]) == ("final-memo", final.FILE, entry)
    out = capsys.readouterr().out
    assert out.startswith(f"Final memo for CIK 47111 at {CUT}: {folder / final.FILE}\n")
    assert cli.main(["deliver", "check", "--folder", str(folder), "--log", str(signed.log)]) == 0
    assert capsys.readouterr().out.startswith(f"Check of {folder / final.FILE}: {len(manifest['figures'])} figures, "
                                              "0 problems\n")  # fmt: skip


def test_the_draft_is_the_credit_memo_the_record_names_memo(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, names={"memo": "credit", "exposure": "memo"})
    decide(env)
    with pytest.raises(committee.Refused, match=r"^the record pins no credit memo as its source 'memo'$"):
        build(env)


def test_the_decisions_own_text_must_pass_the_label_rule(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, text="Hold it.\n\nThen review it (D-999).")
    decide(env)
    with pytest.raises(committee.Refused, match=r"^a statement breaks the label rule: statement \d+ does not start"):
        build(env)
    sample = final.TEMPLATE.replace(final.MARK, "**Judgment.** Hold it, then review it (D-999).")
    assert final.label_problems(sample, committee.known()) == ["cites D-999, which DECISIONS.md does not record"]


@needs_the_price_reports
def test_the_m3_template_is_the_one_of_the_approved_valuation_report():
    approved = json.loads(APPROVED_VALUATION.read_text())
    assert hashlib.sha256(valuation.TEMPLATE.encode()).hexdigest() == approved["template_sha256"]


def test_the_final_valuation_template_is_the_m3_template_plus_listed_edits(signed, tmp_path, capsys):
    v = final.VALUATION
    assert final.reverse(v.template, v.edits) == valuation.TEMPLATE
    assert final.apply(valuation.TEMPLATE, v.edits) == v.template
    assert core.stray_digits(v.template) == [] and "Draft" not in v.template and "DRAFT" not in v.template
    sample = v.template.replace(final.MARK, "**Judgment.** Hold it.")
    assert final.label_problems(sample, committee.known()) == []
    statements = committee.statements(sample)
    captions = [statements[i - 1].split(".**")[0] for i, s in enumerate(statements) if s.startswith("|")]
    assert captions == ["**Assumption"] * 6 + ["**Fact"]  # every modelled table, then the stances

    def label(start):
        (s,) = [s for s in statements if s.split(".** ", 1)[-1].startswith(start)]
        return s.split(".**")[0].lstrip("-* ")

    starts = ("The close was", "The base value rolled", "At {{c_date}}", "Peer quartiles", "P / E has")
    assert [label(s) for s in starts] == ["Fact", "Assumption", "Fact", "Assumption", "Judgment"]  # Codex AAM1
    words = " ".join(v.template.split())
    assert ("The sign-off covers that decision on a simulated exposure only: it endorses no valuation, this one "
            "included, and makes nothing here a recommendation or a price target.") in words  # fmt: skip
    assert final.FINALS == {"final-memo": final.MEMO, "final-valuation": final.VALUATION,
                            "final-case-study": final.CASE}  # fmt: skip
    decide(signed)  # a pack whose record pins no valuation report has no final valuation report
    with pytest.raises(committee.Refused, match=r"^the record pins no valuation report as its source 'valuation'$"):
        final.build(signed.pack, signed.log, signed.verify, signed.ids, built=TODAY, today=TODAY, kind=v)
    out_root = tmp_path / "out"
    argv = [
        "deliver",
        "final-valuation",
        "--pack",
        str(signed.pack),
        "--log",
        str(signed.log),
        "--out-root",
        str(out_root),
    ]
    assert cli.main(argv) == cli.EXIT_QA_FAILED and not out_root.exists()
    assert capsys.readouterr().out == (
        "No final valuation report: the record pins no valuation report as its source 'valuation'\n"
    )
    assert final.check({"kind": "final-stress"}, "", signed.log, signed.verify, signed.ids) == [
        "'final-stress' is not a final"
    ]


def test_the_final_valuation_report_reads_its_drafts_entries_its_comps_cutoff_and_cross_source_quotes(
    tmp_path, monkeypatch, capsys
):
    text = ("Hold the bond; the value per share is {{valuation.per_share}}, the EBITDA multiple "
            "{{valuation.c_ev_ebitda}} and leverage {{memo.debt_ebitda}}.")  # fmt: skip
    env = make(tmp_path, monkeypatch, text=text, kinds=("memo", "exposure", "valuation"))
    entry = decide(env)
    built = final.build(env.pack, env.log, env.verify, env.ids, built=TODAY, today=TODAY, kind=final.VALUATION)
    draft = json.loads((env.drafts["valuation"] / "manifest.json").read_text())
    figures = {f["key"]: f for f in built.manifest["figures"]}
    assert all(figures[f["key"]]["entry_id"] == f["entry_id"] for f in draft["figures"])
    assert (built.manifest["kind"], built.manifest["draft"]) == ("final-valuation", str(env.drafts["valuation"]))
    own = hashlib.sha256((env.drafts["valuation"] / "manifest.json").read_bytes()).hexdigest()
    assert built.manifest["draft_manifest_sha256"] == own  # the valuation draft's manifest, not the memo's
    assert built.manifest["stamp"]["source_cutoffs"] == ["2026-11-27", CUT]  # the comps' own price date
    assert built.manifest["stamp"]["basis"] == ["as_of:2026-11-27", "as_of:2026-11-28", "committee record, no filing",
                                                "simulated, no filing"]  # fmt: skip
    shown = {f["key"]: f["shown"] for f in draft["figures"]}
    lev = {f["key"]: f["shown"] for f in json.loads((env.drafts["memo"] / "manifest.json").read_text())["figures"]}
    assert (f"**Judgment.** Hold the bond; the value per share is {shown['per_share']}, the EBITDA multiple "
            f"{shown['c_ev_ebitda']} and leverage {lev['debt_ebitda']}.") in built.text  # fmt: skip
    comps = next(f for f in draft["figures"] if f["key"] == "c_ev_ebitda")
    assert (comps["as_of"], figures["quote_valuation_c_ev_ebitda"]["entry_id"]) == ("2026-11-27", comps["entry_id"])
    for row in (
        "| value comps | 2026-11-27 |",
        f"| credit ltm | {CUT} |",
        f"| committee decision | {CUT} | {entry[:12]}",
    ):
        assert row in built.text
    assert final.check(built.manifest, built.text, env.log, env.verify, env.ids, today=TODAY) == []
    out_root = tmp_path / "out"
    argv = ["deliver", "final-valuation", "--pack", str(env.pack), "--log", str(env.log), "--out-root", str(out_root)]
    assert cli.main(argv) == 0
    (folder,) = out_root.iterdir()
    assert capsys.readouterr().out.startswith(
        f"Final valuation report for CIK 47111 at {CUT}: {folder / 'final_valuation_report.md'}\n"
    )
    assert cli.main(["deliver", "check", "--folder", str(folder), "--log", str(env.log)]) == 0
    pinned = figures["quote_memo_debt_ebitda"]["entry_id"]  # the memo's entry, quoted across sources
    out = capsys.readouterr().out  # the final pins the draft's entry, so the newer run is only a note (L137)
    assert out.endswith(
        f" figures, 0 problems\n  note: credit ltm at {CUT}: newer entry {env.newer[:12]}; the draft "
        f"quotes {pinned[:12]}\n"
    )


def test_the_final_valuation_report_keeps_the_drafts_comps_entry_over_a_newer_one(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, kinds=("memo", "exposure", "valuation"))
    decide(env)
    comps_figs = tuple(f for f in valuation.FIGS if f.command == valuation.COMPS)
    newer = log_results(env.log, comps_figs, datetime(2026, 12, 16, 9, 0, tzinfo=UTC), start=7000)[valuation.COMPS]
    built = final.build(env.pack, env.log, env.verify, env.ids, built=TODAY, today=TODAY, kind=final.VALUATION)
    draft = {f["key"]: f for f in json.loads((env.drafts["valuation"] / "manifest.json").read_text())["figures"]}
    figures = built.manifest["figures"]
    assert {f["entry_id"] for f in figures if f["command"] == valuation.COMPS} == {draft["c_ev_ebitda"]["entry_id"]}
    assert (
        newer not in json.dumps(built.manifest)
        and final.check(built.manifest, built.text, env.log, env.verify, env.ids, today=TODAY) == []
    )
    swapped = json.loads(json.dumps(built.manifest))
    (fig,) = [f for f in swapped["figures"] if f["key"] == "c_ev_ebitda"]
    fig["entry_id"] = newer
    problems = final.check(swapped, built.text, env.log, env.verify, env.ids, today=TODAY)
    assert (
        f"c_ev_ebitda: entry {newer[:12]} is not {draft['c_ev_ebitda']['entry_id'][:12]}, the one the signed pack pins"
        in problems
    )


def test_the_committee_check_refuses_a_quote_that_would_leave_a_final_unbuildable(tmp_path, monkeypatch, capsys):
    head = next(f.key for f in memo.FIGS if f.command == stress.FIGS[0].command)  # a liquidity headroom figure
    both = "Hold it; stress shows {{stress." + stress.FIGS[0].key + "}} against {{memo." + head + "}}."
    alone = "Hold it; stress shows {{stress." + stress.FIGS[0].key + "}}."
    every = ("memo", "exposure", "valuation", "stress")
    for sub in ("both", "alone", "plain"):
        (tmp_path / sub).mkdir()
    env = make(tmp_path / "both", monkeypatch, text=both, kinds=every, sign=False)
    shown = {k: {f["command"]: f["entry_id"] for f in json.loads((env.drafts[k] / "manifest.json").read_text())
                 ["figures"]} for k in ("memo", "stress")}  # fmt: skip
    old, new = shown["memo"]["liquidity headroom"], shown["stress"]["liquidity headroom"]
    want = (f"liquidity headroom at {CUT}: source stress pins entry {new[:12]}, but entry {old[:12]} is pinned "
            "already; a final quotes one entry per command and cutoff")  # fmt: skip
    result = committee.check(env.pack, env.verify, env.ids, log=env.log, today=TODAY)
    assert old != new and result.finals == ("final-memo", "final-valuation") and not result.final
    assert result.problems == [f"final-memo: {want}", f"final-valuation: {want}"]  # the quotes clash with each other
    refusals = committee.approve(env.pack, committee.pack_sha256(env.pack), env.verify, env.ids, log=env.log,
                                 today=TODAY)  # fmt: skip
    assert f"the pack has a problem: final-memo: {want}" in refusals and not (env.pack / committee.APPROVAL).exists()
    with pytest.raises(committee.Refused, match=r"^the pack is not final: problems: 2, the first: final-memo: "):
        decide(env)
    assert cli.main(["committee", "check", "--folder", str(env.pack), "--log", str(env.log)]) == cli.EXIT_QA_FAILED
    out = capsys.readouterr().out
    assert f"  - final-valuation: {want}\n" in out and out.endswith("  note: finals: final-memo, final-valuation\n")
    env = make(tmp_path / "alone", monkeypatch, text=alone, kinds=every, sign=False)
    result = committee.check(env.pack, env.verify, env.ids, log=env.log, today=TODAY)
    assert [p.split(":")[0] for p in result.problems] == ["final-memo"]  # the valuation report pins no headroom
    env = make(tmp_path / "plain", monkeypatch)  # signed, as every other test's pack: the guard lets it through
    result = committee.check(env.pack, env.verify, env.ids, log=env.log, today=TODAY)
    assert result.problems == [] and result.final and result.finals == ("final-memo",)


def test_a_conditions_record_sentences_read_as_clauses_of_one_sentence():
    """D-192: the signed Hershey pack's sentences end in full stops and start with capitals; inside the final's one
    sentence per condition they lose the full stop, and the pass criterion its capital unless an acronym leads."""
    assert final.clause("The bond holding shows funded {{exposure.bd_funded}} $m.", lower=True) == (
        "the bond holding shows funded {{exposure.bd_funded}} $m"
    )
    assert final.clause("FY2028 principal stays covered.", lower=True) == "FY2028 principal stays covered"
    assert final.clause("CP stays below the cap.", lower=True) == "CP stays below the cap"
    assert final.clause("the funded total stays the same", lower=True) == "the funded total stays the same"
    assert final.clause("Limit the position.") == "Limit the position"
    d = {"text": "Hold.", "dissent": [], "reservations": [{"id": "r", "role": "validator", "text": "Cap it."}],
         "conditions": [{"text": "Keep it small.", "test": "`aegis portfolio hold --cik 47111 --as-of 2026-11-28`",
                         "pass": "The total stays put.", "answers": ["r"]}]}  # fmt: skip
    text = final.block(d, lambda s: s)
    assert "It passes when the total stays put. It answers r (the validator: Cap it)." in text
    assert ".." not in text and "when The" not in text


@pytest.mark.parametrize(
    ("folder", "kind", "manifest_sha", "draft", "entries"),
    [
        ("final_credit_memo", "final-memo", "8fade02b907d427f72119c3a0bd0e78536b51b7a891ff824fa2f4862ba5df893",
         "credit_memo", 9),
        pytest.param("final_valuation_report", "final-valuation",
                     "db7869e0c45d9565579c00c6c97ed172f35f5a60fa7e53453cff18def2ffc511", "valuation_report", 13,
                     marks=needs_the_price_reports),
    ],
)  # fmt: skip
def test_the_approved_finals_are_built_from_the_signed_pack(folder, kind, manifest_sha, draft, entries):
    """The finals Guohuan approved (D-193): each built from clean code on the signed Hershey pack and its logged
    decision, from the approved draft, its text the one its manifest hashes; `aegis deliver check` repeats the chain
    against the local run log."""
    base = Path("docs/deliverables/hsy/2026-11-28")
    raw = (base / folder / "manifest.json").read_bytes()
    m = json.loads(raw)
    text = (base / folder / m["file"]).read_text()
    signed = json.loads(Path("docs/committee/hsy/2026-11-28/approval.json").read_text())
    assert hashlib.sha256(raw).hexdigest() == manifest_sha and m["kind"] == kind and kind in final.FINALS
    assert (m["file"], m["cik"], m["as_of"], m["allow_dirty"]) == (final.FINALS[kind].file, 47111, "2026-11-28", False)
    assert m["code"] == {"commit": "8e506a41bb1ed3dc21dac4fa65d8c69bc856f93a", "dirty_paths": [], "state": "clean"}
    assert (m["pack"], m["pack_sha256"]) == ("docs/committee/hsy/2026-11-28", signed["pack_sha256"])
    assert m["decision_entry"].startswith("05ef8dfc2440") and len(m["entries"]) == entries
    assert m["draft"] == f"docs/deliverables/hsy/2026-11-28/{draft}"
    assert m["draft_manifest_sha256"] == hashlib.sha256((Path(m["draft"]) / "manifest.json").read_bytes()).hexdigest()
    assert m["text_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert text.startswith("*Stamp v1: built 2026-12-17 (UTC);") and ".." not in text.replace("...", "")
    assert "## The committee's decision" in text and "`approve_with_conditions`" in text
