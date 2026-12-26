"""The committee record and its check, on synthetic packs (M5 slice 1b-i; D-179, Codex AAG); its stamp (slice
1b-ii; D-180, Codex AAH); the outcome rule, Guohuan's sign-off and the decision log (slice 2a-i; D-181, D-182, Codex
AAI and AAJ). Every approval here is synthetic, in a temporary folder."""

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from public_copy import needs_the_price_reports

from aegis import cli, runlog, runrecord
from aegis.deliver import committee, core, final
from aegis.deliver.core import Fig

CUT = "2026-11-28"
FIGS = (
    Fig("lev", "credit ltm", ("ltm", "lev"), "x", "LTM", digits=2),
    Fig("ebitda", "credit ltm", ("ltm", "ebitda_usd"), "$m from $", "LTM"),
)
TEMPLATE = "Leverage {{lev}} on EBITDA of {{ebitda}} $m.\n"
STAMP = core.stamp_of(CUT, [("credit ltm", CUT)], "2026-12-16")  # the source is built on 2026-12-15
IDS = committee.Known(frozenset({"119", "177"}), frozenset({"132"}), frozenset({"abcdef012345"}))
OPINIONS = {
    "credit_officer": "# Credit officer\n\n**Fact.** Leverage was {{memo.lev}} on EBITDA of {{memo.ebitda}} $m "
    "(D-119).\n\n- **Judgment.** The headroom is ample.\n"
    "- **Assumption.** Margins hold as in set abcdef012345.\n",
    "equity_analyst": "**Judgment.** The shares are fairly valued.\n",
    "treasury": "**Fact.** The checker's gap is closed\n(L132).\n",
    "validator": "**Judgment.** The figures check; the opinions are argued, not proven (D-177).\n",
}


COND = {
    "text": "Hold the exposure only while the revolver stays as the memo shows it.",
    "test": "`aegis committee check --folder pack` and the memo's leverage of {{memo.lev}}",
    "pass": "the check reports no problem and leverage stays at or below {{memo.lev}}",
    "answers": ["E1", "T1"],
}
OPPOSE = {"stance": "oppose", "reservations": [{"id": "E1", "text": "The valuation is thin."}]}
RULE = "the outcome {} breaks the rule: these stances allow {} (D-181)"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(log):
    def run(folder):
        manifest = json.loads((folder / "manifest.json").read_text())
        return core.check(manifest, (folder / "draft.md").read_text(), TEMPLATE, FIGS, log)

    return run


def write(folder: Path, record: dict, opinions: dict, line: dict | None = None) -> None:
    """Write each opinion's source and rendering under a stamp line (default: the record's), pin each rendering in
    the record, and write the record."""
    src = Path(record["sources"][0]["folder"])
    quotes = {"memo": {f["key"]: f["shown"] for f in json.loads((src / "manifest.json").read_text())["figures"]}}
    for r in record["roles"]:
        (folder / f"{r['role']}.src.md").write_text(opinions[r["role"]])
        shown = committee.QUOTE.sub(lambda m: quotes["memo"].get(m.group(2), m.group(0)), opinions[r["role"]])
        (folder / f"{r['role']}.md").write_text(core.stamp_line(line or record["stamp"]) + "\n\n" + shown)
        r["sha256"] = sha(folder / f"{r['role']}.md")
    (folder / "record.json").write_text(json.dumps(record, indent=2) + "\n")


@pytest.fixture
def pack(tmp_path, monkeypatch):
    monkeypatch.setattr(runrecord, "code_version", lambda: {"state": "clean", "commit": "a" * 40})
    log = tmp_path / "log.jsonl"
    result = {"exit": 0, "ltm": {"lev": "1.6624", "ebitda_usd": "3083800000"}}
    runlog.evidence(
        "credit ltm", 47111, date(2026, 11, 28), {}, {}, result, log=log, now=datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    )
    built = core.build(TEMPLATE, FIGS, log, 47111, CUT, built="2026-12-15")
    src = tmp_path / "memo"
    src.mkdir()
    (src / "draft.md").write_text(built.text)
    (src / "manifest.json").write_text(json.dumps(built.manifest, indent=2, sort_keys=True) + "\n")
    folder = tmp_path / "pack"
    folder.mkdir()
    record = {
        "cik": 47111,
        "issuer": "The Hershey Company",
        "cutoff": CUT,
        "decision": {"outcome": "approve", "text": "Keep the simulated exposure."},
        "sources": [{"name": "memo", "folder": str(src), "manifest_sha256": sha(src / "manifest.json")}],
        "roles": [
            {"role": r, "author": "Codex" if r == "validator" else "Claude", "stance": "support", "conditions": []}
            for r in committee.ROLES
        ],
        "dissent": [],
        "stamp": dict(STAMP),
    }
    write(folder, record, OPINIONS)
    return folder, record, log


def run(folder, log, today="2026-12-17"):
    return committee.check(folder, verify(log), IDS, today=today)


def test_a_sound_pack_checks_but_is_neither_approved_nor_final(pack):
    folder, _, log = pack
    result = run(folder, log)
    assert result.problems == [] and not result.approved and not result.final
    assert result.notes == ["not final: Guohuan has not signed off this pack"]
    assert result.finals == ()  # its source is no draft a final rests on (D-188)
    assert (
        (folder / "credit_officer.md")
        .read_text()
        .startswith(
            "*Stamp v1: built 2026-12-16 (UTC); filing basis as_of:2026-11-28; as of 2026-11-28; source cutoffs "
            "2026-11-28.*\n\n# Credit officer\n\n**Fact.** Leverage was 1.66x on EBITDA of 3,083.8 $m (D-119)."
        )
    )
    assert committee.statements(OPINIONS["treasury"]) == ["**Fact.** The checker's gap is closed (L132)."]
    assert len(committee.statements(OPINIONS["credit_officer"])) == 3


def test_every_statement_starts_with_one_label_and_cites_what_it_needs(pack):
    folder, record, log = pack
    opinions = dict(
        OPINIONS,
        equity_analyst=(
            "The outlook is stable.\n\n**Fact.** Leverage is low (D-119). **Judgment.** That suffices.\n\n"
            "- **Fact.** Leverage was {{memo.lev}}.\n- **Fact.** Nothing is cited.\n"
            "- **Assumption.** Margins hold.\n- **Assumption.** As D-119 sets.\n- Judgment: unlabelled.\n"
            "- It is fine. **Judgment.** Truly.\n"
        ),
    )
    write(folder, record, opinions)
    assert run(folder, log).problems == [
        "equity_analyst: statement 1 does not start with a label (Fact, Assumption or Judgment): "
        "'The outlook is stable.'",
        "equity_analyst: statement 2 mixes 2 labels; split it",
        "equity_analyst: statement 3 is a Fact that cites no decision or limitation (a quoted figure alone is not "
        "a source)",
        "equity_analyst: statement 4 is a Fact that cites no decision or limitation",
        "equity_analyst: statement 5 is an Assumption that cites no frozen assumption set or decision",
        "equity_analyst: statement 7 does not start with a label (Fact, Assumption or Judgment): "
        "'Judgment: unlabelled.'",
        "equity_analyst: statement 8 does not start with a label (Fact, Assumption or Judgment): "
        "'It is fine. **Judgment.** Truly.'",
    ]


def test_cited_ids_must_exist(pack):
    folder, record, log = pack
    opinions = dict(
        OPINIONS,
        treasury="**Fact.** As D-999 and L999 record.\n\n**Assumption.** Margins hold as in set 0123456789ab.\n",
    )
    write(folder, record, opinions)
    assert run(folder, log).problems == [
        "treasury: cites D-999, which DECISIONS.md does not record",
        "treasury: cites L999, which LIMITATIONS.md does not record",
        "treasury: cites set 0123456789ab, which the frozen ledger does not record",
    ]


def test_figures_come_only_from_a_pinned_source_that_checks_and_render_exactly(pack):
    folder, record, log = pack
    text = (folder / "credit_officer.md").read_text()
    swapped = text.replace("1.66x", "@").replace("3,083.8", "1.66x").replace("@", "3,083.8")
    (folder / "credit_officer.md").write_text(swapped)
    record["roles"][0]["sha256"] = sha(folder / "credit_officer.md")
    (folder / "record.json").write_text(json.dumps(record))
    assert run(folder, log).problems == [
        "credit_officer: the opinion is not its source rendered from the pinned sources: line 5, column 24: "
        "expected 'act.** Leverage was 1.66x on EBITDA of 3', found 'act.** Leverage was 3,083.8 on EBITDA of'"
    ]
    opinions = dict(
        OPINIONS, validator="**Judgment.** Fine: {{memo.nope}}, {{lev}} (D-177).\n\n**Judgment.** Near 2x.\n"
    )
    write(folder, record, opinions)
    assert run(folder, log).problems == [
        "validator: quotes memo.nope, which no pinned source that checks defines",
        "validator: a reference without its deliverable's name; write {{memo.key}}",
        "validator: types numbers outside quotes and references: 2x.",
    ]


def test_a_source_is_read_only_as_pinned_and_after_its_own_check(pack):
    folder, record, log = pack
    src = Path(record["sources"][0]["folder"])
    manifest = json.loads((src / "manifest.json").read_text())
    (src / "manifest.json").write_text(json.dumps(manifest, indent=1))
    found = run(folder, log).problems
    assert found == [
        "source memo: its manifest is not the one the record pins",
        "credit_officer: quotes memo.ebitda, memo.lev, which no pinned source that checks defines",
    ]
    record["sources"][0]["manifest_sha256"] = sha(src / "manifest.json")
    (src / "draft.md").write_text((src / "draft.md").read_text().replace("1.66x", "1.67x"))
    write(folder, record, OPINIONS)
    found = run(folder, log).problems
    assert found[0].startswith("source memo: the draft") and found[-1].startswith("credit_officer: quotes memo.")
    (src / "draft.md").write_text((src / "draft.md").read_text().replace("1.67x", "1.66x"))
    twice = dict(record, sources=[*record["sources"], dict(record["sources"][0], name="Memo")])
    write(folder, twice, OPINIONS)
    assert run(folder, log).problems == ["source 'Memo': a source's name is lower-case letters and used once"]
    twice["sources"][1]["name"] = "memo"
    write(folder, twice, OPINIONS)
    assert run(folder, log).problems == ["source 'memo': a source's name is lower-case letters and used once"]
    other = dict(record, cutoff="2026-11-27")
    write(folder, other, OPINIONS)
    assert run(folder, log).problems[0] == "source memo: is for CIK 47111 at 2026-11-28, not CIK 47111 at 2026-11-27"


def test_the_record_names_four_roles_and_exactly_the_dissent_its_stances_imply(pack):
    folder, record, log = pack
    roles = record["roles"]
    roles[1].update(OPPOSE)
    roles[2].update(
        stance="support_with_conditions", conditions=[{"id": "T1", "text": "Keep the revolver", "met": False}]
    )
    record["decision"] = {"outcome": "approve_with_conditions", "text": "Hold it.", "conditions": [COND]}
    write(folder, record, OPINIONS)
    assert run(folder, log).problems == [
        "the dissent names no role, but the stances make equity_analyst, treasury dissent"
    ]
    record["dissent"] = [{"role": "equity_analyst", "reason": "Overvalued."}, {"role": "treasury", "reason": " "}]
    write(folder, record, OPINIONS)
    assert run(folder, log).problems == ["the dissent of treasury gives no reason"]
    roles[2]["conditions"][0]["met"] = True
    record["dissent"] = [{"role": "equity_analyst", "reason": "Overvalued."}]
    write(folder, record, OPINIONS)
    assert run(folder, log).problems == []
    record["decision"] = {"outcome": "decline", "text": "Do not hold it."}
    roles[1].update(stance="withhold", reservations=[])
    write(folder, record, OPINIONS)
    assert run(folder, log).problems == [
        "the dissent names equity_analyst, but the stances make credit_officer, equity_analyst, treasury, validator "
        "dissent"
    ]
    record["decision"] = {"outcome": "keep", "text": ""}
    roles[0].update(stance="maybe", conditions=[{"text": "x", "met": True}])
    roles[3].update(author="Claude")
    record["dissent"] = [{"role": r, "reason": "No."} for r in ("equity_analyst",)]
    write(folder, record, OPINIONS)
    assert run(folder, log).problems == [
        "the decision 'keep' is not one of approve, approve_with_conditions, decline",
        "the decision gives no text",
        "credit_officer: the stance 'maybe' is not one of support, support_with_conditions, oppose, withhold",
        "credit_officer: conditions belong to support with conditions, and it needs at least one",
        "validator: drafted by Claude, who drafted another opinion; the validator is independent (D-177)",
    ]


def test_the_pack_holds_only_what_the_record_names_and_reserves_the_stamp(pack):
    folder, record, log = pack
    del record["roles"][3]
    record["stamp"] = {"built": None}
    write(folder, record, OPINIONS, line=STAMP)
    (folder / "ceo.md").write_text("Buy.\n")
    (folder / ".DS_Store").write_text("x")
    assert run(folder, log).problems == [
        "the record's roles are credit_officer, equity_analyst, treasury, not credit_officer, equity_analyst, "
        "treasury, validator once each",
        "the stamp's fields are not version, built, basis, as_of, source_cutoffs",
        "the pack holds ceo.md, which the record does not name",
    ]
    (folder / "credit_officer.md").unlink()
    record["roles"][1]["sha256"] = "0" * 64
    (folder / "record.json").write_text(json.dumps(record))
    found = run(folder, log).problems
    assert any(p.startswith("credit_officer: no opinion: ") for p in found)
    assert "equity_analyst: equity_analyst.md is not the file the record pins" in found


def test_an_approval_binds_the_exact_pack_and_an_edit_voids_it(pack):
    folder, record, log = pack
    approval = {"by": "Guohuan", "date": "2026-12-16", "pack_sha256": committee.pack_sha256(folder)}
    (folder / "approval.json").write_text(json.dumps(approval))
    (folder / ".DS_Store").write_text("x")
    result = run(folder, log)
    assert result.problems == [] and result.approved and result.final
    assert result.notes == [f"approved by Guohuan on 2026-12-16 (pack {approval['pack_sha256'][:12]})",
                            "final: the pack checks, its stamp holds and Guohuan approved it"]  # fmt: skip
    write(folder, record, dict(OPINIONS, treasury="**Judgment.** Fine.\n"))  # edited and the record rehashed
    result = run(folder, log)
    now = committee.pack_sha256(folder)
    assert not result.approved and result.problems == [
        f"the approval is for pack {approval['pack_sha256'][:12]}, but the pack is now {now[:12]}: the approval is void"
    ]
    (folder / "approval.json").write_text(json.dumps(dict(approval, pack_sha256=now)))
    record["dissent"] = [{"role": "treasury", "reason": "No."}]
    (folder / "record.json").write_text(json.dumps(record))
    (folder / "approval.json").write_text(json.dumps(dict(approval, pack_sha256=committee.pack_sha256(folder))))
    result = run(folder, log)
    assert not result.approved and result.problems == [
        "the dissent names treasury, but the stances make no role dissent"
    ]
    assert result.notes[0].endswith("; not valid while the pack has problems") and not result.final
    assert (
        result.notes[1] == "not final: the pack has problems" and result.finals is None
    )  # the guard needs a sound pack
    record["dissent"] = []
    write(folder, record, OPINIONS)
    now = committee.pack_sha256(folder)
    (folder / "approval.json").write_text(json.dumps(dict(approval, by="Claude", pack_sha256=now)))
    assert run(folder, log).problems == ["the approval is by 'Claude'; only Guohuan signs off a pack (D-177)"]
    for day in ("2026-12-15", "2026-12-18"):  # before the pack was built, or after today (Codex AAH2)
        (folder / "approval.json").write_text(json.dumps(dict(approval, date=day, pack_sha256=now)))
        assert run(folder, log).problems == [
            f"the approval is dated {day}, outside the pack's build date (2026-12-16) to today (2026-12-17)"
        ]


def test_known_reads_the_recorded_ids():
    ids = committee.known()
    assert {"119", "177", "178"} <= ids.decisions and "132" in ids.limitations
    assert "45040ec5934d" in ids.sets


def test_the_committee_command_checks_a_pack(pack, monkeypatch, capsys):
    folder, record, log = pack
    monkeypatch.setattr(cli, "_deliverable", lambda f, lg: ({}, "draft.md", verify(log)(f)))
    monkeypatch.setattr(committee, "known", lambda: IDS)
    assert cli.main(["committee", "check", "--folder", str(folder)]) == 0
    out = capsys.readouterr().out
    assert (
        out
        == f"Check of committee pack {folder}: 0 problems\n  note: not final: Guohuan has not signed off this pack\n"
        "  note: finals: none\n"
    )
    record["dissent"] = [{"role": "treasury", "reason": "No."}]
    (folder / "record.json").write_text(json.dumps(record))
    assert cli.main(["committee", "check", "--folder", str(folder)]) == cli.EXIT_QA_FAILED
    assert "  - the dissent names treasury, but the stances make no role dissent\n" in capsys.readouterr().out
    (folder / "record.json").unlink()
    assert cli.main(["committee", "check", "--folder", str(folder)]) == cli.EXIT_NOT_FOUND


def test_the_pack_stamp_is_recomputed_from_its_sources_and_opens_every_opinion(pack, monkeypatch):
    folder, record, log = pack
    record["stamp"] = dict(STAMP, basis=["as_of:2026-11-27"], source_cutoffs=["2026-11-27", "2026-11-28"])
    write(folder, record, OPINIONS, line=STAMP)
    assert run(folder, log).problems == [
        "the stamp's basis is ['as_of:2026-11-27'], not ['as_of:2026-11-28']",
        "the stamp's source_cutoffs is ['2026-11-27', '2026-11-28'], not ['2026-11-28']",
    ]
    for built, problem in (
        ("2026-12-14", "the stamp says built 2026-12-14, before the latest entry it rests on (2026-12-15)"),
        ("2026-12-18", "the stamp says built 2026-12-18, after today (2026-12-17)"),
    ):  # the source was built on 2026-12-15, so the pack cannot be older
        record["stamp"] = dict(STAMP, built=built)
        write(folder, record, OPINIONS)
        assert run(folder, log).problems == [problem]
    record["stamp"] = dict(STAMP)
    write(folder, record, OPINIONS, line=dict(STAMP, built="2026-12-15"))  # opinions under another stamp
    found = run(folder, log).problems
    assert len(found) == 4 and found[0].startswith(
        "credit_officer: the opinion is not its source rendered from the pinned sources: line 1, column 27: "
    )
    src = Path(record["sources"][0]["folder"])  # an approved M3 draft carries no stamp of its own (D-122)
    manifest = json.loads((src / "manifest.json").read_text())
    del manifest["stamp"]
    text = (src / "draft.md").read_text().split("\n\n", 1)[1]
    manifest["text_sha256"] = hashlib.sha256(text.encode()).hexdigest()
    (src / "draft.md").write_text(text)
    (src / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    record["sources"][0]["manifest_sha256"] = sha(src / "manifest.json")
    write(folder, record, OPINIONS)
    assert run(folder, log).problems == [
        "source memo: the draft has no stamp; only the three approved M3 drafts (D-122) may lack one",
        "credit_officer: quotes memo.ebitda, memo.lev, which no pinned source that checks defines",
    ]
    monkeypatch.setattr(core, "UNSTAMPED", frozenset({core.manifest_sha256(manifest)}))
    assert run(folder, log).problems == []  # a verified M3 draft supports a stamped pack (Codex AAH4)
    record["stamp"] = dict(STAMP, built="2026-12-14")  # the source's own entry, of 2026-12-14, is now the floor
    write(folder, record, OPINIONS)
    assert run(folder, log).problems == []
    record["stamp"] = dict(STAMP, built="2026-12-13")
    write(folder, record, OPINIONS)
    assert run(folder, log).problems == [
        "the stamp says built 2026-12-13, before the latest entry it rests on (2026-12-14)"
    ]


def decide(folder, record, log, outcome, conditions=(), dissent=()):
    """Write the decision and the dissent, and return the pack's problems."""
    record["decision"] = {"outcome": outcome, "text": "Hold the simulated exposure.", "conditions": list(conditions)}
    record["dissent"] = [{"role": r, "reason": "Too thin."} for r in dissent]
    write(folder, record, OPINIONS)
    return run(folder, log).problems


def test_the_outcome_follows_the_stances_by_rule(pack):
    folder, record, log = pack
    roles = {r["role"]: r for r in record["roles"]}
    assert decide(folder, record, log, "approve") == []
    assert decide(folder, record, log, "decline", dissent=committee.ROLES) == [RULE.format("decline", "approve")]
    assert decide(folder, record, log, "approve_with_conditions", [COND]) == [
        RULE.format("approve_with_conditions", "approve"),
        "condition 1 answers E1, which is no reservation",
        "condition 1 answers T1, which is no reservation",
    ]
    for role in ("credit_officer", "validator"):  # either one's opposition forces a decline
        roles[role].update(OPPOSE)
        assert decide(folder, record, log, "approve_with_conditions", [dict(COND, answers=["E1"])], [role]) == [
            RULE.format("approve_with_conditions", "decline")
        ]
        assert decide(folder, record, log, "decline", dissent=committee.ROLES) == []
        roles[role].update(stance="support", reservations=[])
    roles["equity_analyst"].update(OPPOSE)  # another role's opposition is answered by conditions, or declined
    assert decide(folder, record, log, "approve", dissent=["equity_analyst"]) == [
        RULE.format("approve", "approve_with_conditions or decline")
    ]
    assert decide(folder, record, log, "approve_with_conditions", [dict(COND, answers=["T1"])], ["equity_analyst"]) == [
        "condition 1 answers T1, which is no reservation",
        "no condition answers the reservation E1",
    ]
    assert (
        decide(folder, record, log, "approve_with_conditions", [dict(COND, answers=["E1"])], ["equity_analyst"]) == []
    )
    assert decide(folder, record, log, "decline", dissent=committee.ROLES) == []
    assert decide(folder, record, log, "decline", [COND], committee.ROLES) == [
        "only approve with conditions names conditions"
    ]


def test_each_reservation_has_an_id_and_each_condition_answers_one_with_a_test_and_a_pass(pack):
    folder, record, log = pack
    roles = {r["role"]: r for r in record["roles"]}
    roles["treasury"].update(
        stance="support_with_conditions", conditions=[{"id": "T1", "text": "Keep it", "met": True}]
    )
    assert decide(folder, record, log, "approve_with_conditions", [dict(COND, answers=["T1"])]) == []
    assert decide(folder, record, log, "approve_with_conditions") == [
        "approve with conditions names no condition",
        "no condition answers the reservation T1",
    ]
    bad = [
        {"text": " ", "test": "Leverage stays at {{memo.lev}} or less.", "pass": "It does.", "answers": ["T1"]},
        {"text": "Watch the revolver.", "test": "Someone looks at it.", "pass": " ", "answers": "T1"},
        {
            "text": "Leverage under 3x.",
            "test": "{{memo.capex}} holds; `aegis committee check --folder x2` is clean at 2x.",
            "pass": "below 3x",
            "answers": ["V1"],
        },
        {
            "text": "Run them.",
            "test": "`aegis committee approve --pack` fails, `aegis model --cik 4711 --as-of 2026-11-28` and "
            "`aegis model --cik 47111 --as-of 2026-11-28` run.",
            "pass": "As said.",
            "answers": ["T1"],
        },
    ]
    assert decide(folder, record, log, "approve_with_conditions", bad) == [
        "condition 1 gives no text",
        "condition 2 answers no reservation: name the reservation ids it answers",
        "condition 2 is not testable: its test quotes no figure and gives no `aegis` command",
        "condition 2 gives no pass criterion",
        "condition 3 answers V1, which is no reservation",
        "condition 3 types 3x.; quote each figure from a pinned source",
        "condition 3's pass criterion types 3x; quote each figure from a pinned source",
        "condition 3's test types 2x., x2; quote each figure from a pinned source",
        "condition 3's test quotes memo.capex, which no pinned source that checks defines",
        "condition 4's test gives `aegis committee approve --pack`, which is not an `aegis` command line",
        "condition 4's test types 4711; quote each figure from a pinned source",
    ]
    assert decide(folder, record, log, "approve_with_conditions", {"text": "Hold."}) == [
        "the decision's conditions are not a list of conditions"
    ]
    roles["treasury"]["conditions"][0].pop("id")
    roles["equity_analyst"].update(stance="oppose", reservations=[{"id": "E1", "text": " "}])
    roles["validator"].update(reservations=[{"id": "V1", "text": "None."}])
    assert decide(folder, record, log, "approve_with_conditions", [COND], ["equity_analyst"]) == [
        "equity_analyst: an opposition names its reservations, each with an id and a text",
        "treasury: reservation 1 gives no id",
        "validator: only an opposition names reservations",
        "condition 1 answers E1, which is no reservation",
        "condition 1 answers T1, which is no reservation",
    ]
    roles["treasury"]["conditions"][0]["id"] = "E1"
    roles["equity_analyst"]["reservations"][0]["text"] = "Cover is thin."
    roles["validator"].pop("reservations")
    assert decide(folder, record, log, "approve_with_conditions", [COND], ["equity_analyst"]) == [
        "the reservation id E1 is used twice",
        "condition 1 answers T1, which is no reservation",
    ]


def test_the_records_own_text_types_no_figure(pack):
    folder, record, log = pack
    record["roles"][1].update(stance="oppose", reservations=[{"id": "E1", "text": "Cover is 2x thinner."}])
    record["decision"] = {
        "outcome": "approve_with_conditions",
        "text": "Hold USD 50m while leverage is {{memo.lev}} (D-177).",
        "conditions": [dict(COND, answers=["E1"])],
    }
    reason = "At {{memo.ebitda}} $m cover is thinner ({{memo.fcf}})."
    record["dissent"] = [{"role": "equity_analyst", "reason": reason}]
    write(folder, record, OPINIONS)
    assert run(folder, log).problems == [
        "the reservation E1 types 2x; quote each figure from a pinned source",
        "the decision types 50m; quote each figure from a pinned source",
        "the dissent of equity_analyst quotes memo.fcf, which no pinned source that checks defines",
    ]


def test_an_unresolved_withhold_blocks_sign_off(pack):
    folder, record, log = pack
    record["roles"][3]["stance"] = "withhold"
    assert decide(folder, record, log, "decline", dissent=committee.ROLES) == []
    now = committee.pack_sha256(folder)
    assert run(folder, log).notes == ["not final: validator withholds; an unresolved withhold blocks sign-off (D-181)"]
    assert committee.approve(folder, now, verify(log), IDS, today="2026-12-17") == [
        "validator withholds; an unresolved withhold blocks sign-off (D-181)"
    ]
    assert not (folder / "approval.json").exists()
    (folder / "approval.json").write_text(json.dumps({"by": "Guohuan", "date": "2026-12-17", "pack_sha256": now}))
    result = run(folder, log)
    assert not result.final and result.problems == [
        "the approval is void: validator withholds, and an unresolved withhold blocks sign-off (D-181)"
    ]


def test_only_the_exact_pack_reviewed_is_approved_after_a_fresh_check(pack):
    folder, record, log = pack
    now = committee.pack_sha256(folder)

    def approve(reviewed):
        return committee.approve(folder, reviewed, verify(log), IDS, today="2026-12-17")

    assert approve(now[:12]) == [
        "give the full SHA-256 of the pack reviewed, its sixty-four hex digits",
        f"the pack is now {now}, not the {now[:12]} reviewed",
    ]
    assert approve("0" * 64) == [f"the pack is now {now}, not the {'0' * 64} reviewed"]
    record["dissent"] = [{"role": "treasury", "reason": "No."}]
    (folder / "record.json").write_text(json.dumps(record, indent=2) + "\n")
    assert approve(committee.pack_sha256(folder)) == [
        "the pack has a problem: the dissent names treasury, but the stances make no role dissent"
    ]
    assert not (folder / "approval.json").exists()
    record["dissent"] = []
    (folder / "record.json").write_text(json.dumps(record, indent=2) + "\n")
    assert committee.pack_sha256(folder) == now and approve(now) == []
    approval = json.loads((folder / "approval.json").read_text())
    assert approval == {"by": "Guohuan", "date": "2026-12-17", "pack_sha256": now}
    result = run(folder, log)
    assert result.final and result.notes == [
        f"approved by Guohuan on 2026-12-17 (pack {now[:12]})",
        "final: the pack checks, its stamp holds and Guohuan approved it",
    ]
    assert approve(now) == ["the pack already has approval.json; only Guohuan removes one"]


def test_a_final_packs_decision_is_logged_once_from_clean_code(pack, monkeypatch):
    folder, _, log = pack
    with pytest.raises(committee.Refused, match=r"^the pack is not final: not final: Guohuan has not signed off"):
        committee.log_decision(folder, verify(log), IDS, log=log, today="2026-12-17")
    with pytest.raises(committee.Refused, match=r"^the pack is not final: problems: 1, the first: the stamp says"):
        committee.log_decision(folder, verify(log), IDS, log=log, today="2026-12-15")
    now = committee.pack_sha256(folder)
    assert committee.approve(folder, now, verify(log), IDS, today="2026-12-17") == []
    when = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
    with monkeypatch.context() as m:  # a decision is logged from committed code only, so it is never logged twice
        m.setattr(runrecord, "code_version", lambda: {"state": "dirty", "commit": "a" * 40})
        with pytest.raises(committee.Refused, match=r"^the code is dirty, not clean: a decision is logged once"):
            committee.log_decision(folder, verify(log), IDS, log=log, today="2026-12-17", now=when)
    assert len(runlog.read_log(log)) == 1
    entry = committee.log_decision(folder, verify(log), IDS, log=log, today="2026-12-17", now=when)
    line = runlog.read_log(log)[-1]
    assert (line["entry_id"], line["command"], line["cik"], line["as_of"]) == (entry, "committee decision", 47111, CUT)
    assert {k: v["sha256"] for k, v in line["inputs"].items()} == {
        "approval": sha(folder / "approval.json"),
        "record": sha(folder / "record.json"),
    }
    assert line["result"] == {
        "exit": 0,
        "outcome": "approve",
        "text": "Keep the simulated exposure.",
        "conditions": [],
        "stances": dict.fromkeys(committee.ROLES, "support"),
        "reservations": [],
        "dissent": [],
        "pack_sha256": now,
        "approved_by": "Guohuan",
        "approved_on": "2026-12-17",
        "built": "2026-12-16",
    }
    again = f"^the decision of pack {now[:12]} is logged already, on 2026-12-17T09"
    with pytest.raises(committee.Refused, match=again):
        committee.log_decision(folder, verify(log), IDS, log=log, today="2026-12-17")
    assert len(runlog.read_log(log)) == 2


def test_the_committee_commands_approve_and_log(pack, monkeypatch, capsys):
    folder, _, log = pack
    monkeypatch.setattr(cli, "_deliverable", lambda f, lg: ({}, "draft.md", verify(log)(f)))
    monkeypatch.setattr(committee, "known", lambda: IDS)
    monkeypatch.setattr(core, "today_utc", lambda: "2026-12-17")
    now = committee.pack_sha256(folder)
    assert cli.main(["committee", "log", "--folder", str(folder), "--log", str(log)]) == cli.EXIT_QA_FAILED
    out = capsys.readouterr().out
    assert out == "Not logged: the pack is not final: not final: Guohuan has not signed off this pack\n"
    assert cli.main(["committee", "approve", "--folder", str(folder), "--pack", now[:12]]) == cli.EXIT_QA_FAILED
    out = capsys.readouterr().out
    assert out.startswith(f"Not approved: committee pack {folder}; nothing written\n  - give the full SHA-256")
    assert cli.main(["committee", "approve", "--folder", str(folder), "--pack", now]) == 0
    out = capsys.readouterr().out
    assert out == f"Approved by Guohuan: committee pack {folder} (pack {now[:12]}); wrote approval.json\n"
    assert cli.main(["committee", "log", "--folder", str(folder), "--log", str(log)]) == 0
    entry = runlog.read_log(log)[-1]["entry_id"]
    assert capsys.readouterr().out == f"Logged the decision of committee pack {folder}: entry {entry[:12]}\n"
    assert cli.main(["committee", "log", "--folder", str(folder), "--log", str(log)]) == cli.EXIT_QA_FAILED
    assert "is logged already" in capsys.readouterr().out
    assert cli.main(["committee", "approve", "--folder", str(folder), "--pack", now]) == cli.EXIT_QA_FAILED
    assert capsys.readouterr().out.endswith("  - the pack already has approval.json; only Guohuan removes one\n")
    for name in ("approval.json", "record.json"):
        (folder / name).unlink()
    assert cli.main(["committee", "approve", "--folder", str(folder), "--pack", now]) == cli.EXIT_NOT_FOUND
    assert cli.main(["committee", "log", "--folder", str(folder), "--log", str(log)]) == cli.EXIT_NOT_FOUND


@needs_the_price_reports
def test_the_signed_hershey_pack_is_the_one_fixed_blind_and_approved():
    """The Hershey pack Guohuan signed (D-190, D-191): Claude's three opinions are the ones fixed by SHA-256 in D-189
    before Codex was asked for the validator's; each rendering is its source under the pack's stamp; the stances, the
    outcome and the conditions are the record's; both finals can be built on it; the approval binds this exact pack.
    The sources' entries are checked against the local run log by `aegis committee check`."""
    folder = Path("docs/committee/hsy/2026-11-28")
    record = json.loads((folder / committee.RECORD).read_text())
    assert json.loads((folder / committee.APPROVAL).read_text()) == {
        "by": "Guohuan", "date": "2026-12-17", "pack_sha256": committee.pack_sha256(folder)
    }  # fmt: skip
    assert committee.pack_sha256(folder) == "ecc65ffa3e729dec663c5dfb320d040ed76aa2d9f5cc0650ef86c496e8707c17"
    quotes, manifests, figures = {}, {}, []
    for s in record["sources"]:
        raw = (Path(s["folder"]) / "manifest.json").read_bytes()
        assert hashlib.sha256(raw).hexdigest() == s["manifest_sha256"]
        m = manifests[s["name"]] = json.loads(raw)
        quotes[s["name"]] = {f["key"]: f["shown"] for f in m["figures"]}
        figures += [(f["command"], f.get("as_of", m["as_of"])) for f in m["figures"]]
    assert list(manifests) == ["memo", "valuation", "stress", "exposure"]
    assert record["stamp"] == core.stamp_of("2026-11-28", figures, "2026-12-17")
    fixed = next(x for x in Path("docs/DECISIONS.md").read_text().splitlines() if x.startswith("| D-189 |"))
    for r in record["roles"]:
        assert committee._opinion(folder, r, quotes, committee.known(), record["stamp"]) == []
        source = hashlib.sha256((folder / f"{r['role']}.src.md").read_bytes()).hexdigest()
        if r["role"] == "validator":
            assert r["author"] == "Codex" and source not in fixed
        else:  # fixed before the validator's opinion was asked for (D-189; Codex AAI3, AAN1)
            assert r["author"] == "Claude" and source in fixed and r["sha256"] in fixed
    assert {r["role"]: r["stance"] for r in record["roles"]} == {
        "credit_officer": "support_with_conditions", "equity_analyst": "support", "treasury": "support",
        "validator": "support_with_conditions",
    }  # fmt: skip
    assert committee._roles(record) == [] and committee._outcome(record, quotes) == []
    assert record["decision"]["outcome"] == "approve_with_conditions" and record["dissent"] == []
    answers = [a for c in record["decision"]["conditions"] for a in c["answers"]]
    assert answers == ["hold-limit", "co-retest", "liquidity-review"]
    assert final.clashes(record, manifests) == ([], ["final-memo", "final-valuation"])


def test_fluors_pack_is_fixed_blind_and_blocked_by_its_withhold():
    """Fluor's pack (D-198, D-199): Claude's three opinions are the ones fixed by SHA-256 in D-198 before Codex was
    asked for the validator's; each rendering is its source under the pack's stamp; the validator's opposition forces
    a decline that every role dissents from; the equity analyst's withhold blocks sign-off, so there is no approval
    and the pack is not final. The source's entries are checked against the local run log by `aegis committee
    check`."""
    folder = Path("docs/committee/flr/2026-11-28")
    record = json.loads((folder / committee.RECORD).read_text())
    assert not (folder / committee.APPROVAL).exists()
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [committee.RECORD] + [f"{r}{x}" for r in committee.ROLES for x in (".md", ".src.md")]
    )
    raw = Path("docs/deliverables/flr/2026-11-28/case_study/manifest.json").read_bytes()
    m = json.loads(raw)
    assert record["sources"] == [{"name": "case", "folder": "docs/deliverables/flr/2026-11-28/case_study",
                                  "manifest_sha256": hashlib.sha256(raw).hexdigest()}]  # fmt: skip
    quotes = {"case": {f["key"]: f["shown"] for f in m["figures"]}}
    assert record["stamp"] == core.stamp_of("2026-11-28", [(f["command"], "2026-11-28") for f in m["figures"]],
                                            "2026-12-17")  # fmt: skip
    fixed = next(x for x in Path("docs/DECISIONS.md").read_text().splitlines() if x.startswith("| D-198 |"))
    for r in record["roles"]:
        assert committee._opinion(folder, r, quotes, committee.known(), record["stamp"]) == []
        source = hashlib.sha256((folder / f"{r['role']}.src.md").read_bytes()).hexdigest()
        if r["role"] == "validator":
            assert r["author"] == "Codex" and source not in fixed
            assert source == "69cd61cb333d4389d05625c30b0faff86c4a340e3334e899cedc7e9a0c590166"
        else:
            assert r["author"] == "Claude" and source in fixed and r["sha256"] in fixed
    assert {r["role"]: r["stance"] for r in record["roles"]} == {
        "credit_officer": "support_with_conditions", "equity_analyst": "withhold", "treasury": "support",
        "validator": "oppose",
    }  # fmt: skip
    assert committee._roles(record) == [] and committee._outcome(record, quotes) == []
    assert record["decision"]["outcome"] == "decline" and record["decision"]["conditions"] == []
    assert sorted(d["role"] for d in record["dissent"]) == sorted(committee.ROLES)
    assert committee._withholding(record) == ["equity_analyst"]


def test_the_signed_apple_pack_is_the_one_fixed_blind_and_approved():
    """Apple's pack (D-201, D-202): Claude's three opinions are the ones fixed by SHA-256 in D-201 before Codex was
    asked for the validator's; each rendering is its source under the pack's stamp; no role opposes or withholds, so
    the decision approves with two conditions answering every reservation and no role dissents; Guohuan's approval
    (D-203) binds this exact pack. The source's entries are checked against the local run log by `aegis committee
    check`."""
    folder = Path("docs/committee/aapl/2026-11-28")
    record = json.loads((folder / committee.RECORD).read_text())
    raw = Path("docs/deliverables/aapl/2026-11-28/case_study/manifest.json").read_bytes()
    m = json.loads(raw)
    assert record["sources"] == [{"name": "case", "folder": "docs/deliverables/aapl/2026-11-28/case_study",
                                  "manifest_sha256": hashlib.sha256(raw).hexdigest()}]  # fmt: skip
    quotes = {"case": {f["key"]: f["shown"] for f in m["figures"]}}
    assert record["stamp"] == core.stamp_of("2026-11-28", [(f["command"], "2026-11-28") for f in m["figures"]],
                                            "2026-12-17")  # fmt: skip
    fixed = next(x for x in Path("docs/DECISIONS.md").read_text().splitlines() if x.startswith("| D-201 |"))
    for r in record["roles"]:
        assert committee._opinion(folder, r, quotes, committee.known(), record["stamp"]) == []
        source = hashlib.sha256((folder / f"{r['role']}.src.md").read_bytes()).hexdigest()
        if r["role"] == "validator":
            assert r["author"] == "Codex" and source not in fixed
            assert source == "b601c5820cf07be3375377b8809f18503eb685cbaacf9b422e91b069f86fba2c"
        else:
            assert r["author"] == "Claude" and source in fixed and r["sha256"] in fixed
    assert {r["role"]: r["stance"] for r in record["roles"]} == {
        "credit_officer": "support_with_conditions", "equity_analyst": "support", "treasury": "support",
        "validator": "support_with_conditions",
    }  # fmt: skip
    assert committee._roles(record) == [] and committee._outcome(record, quotes) == []
    assert record["decision"]["outcome"] == "approve_with_conditions" and record["dissent"] == []
    answers = [a for c in record["decision"]["conditions"] for a in c["answers"]]
    assert answers == ["commitment-limit", "co-retest", "annual-review"]
    assert committee._withholding(record) == []
    assert json.loads((folder / committee.APPROVAL).read_text()) == {
        "by": "Guohuan", "date": "2026-12-17", "pack_sha256": committee.pack_sha256(folder)
    }  # fmt: skip
    assert committee.pack_sha256(folder) == "93e617eefa28ae2675a86d1399adb65573f35cdfb8c1bfd0c1ce5dad581bef1f"
