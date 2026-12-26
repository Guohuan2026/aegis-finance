"""The final case study (M5 slice 3a-ii; D-194, D-196): a signed pack on one issuer's case study, its decision logged,
and the final built from the entries the approved case study pins, its template the case study's plus listed edits."""

from __future__ import annotations

import json
import types
from datetime import UTC, datetime

import pytest
from test_case import FYE, NOV, OFF, ON, _log
from test_final import sha, write

from aegis import cli, runrecord
from aegis.deliver import case, committee, core, final

CUT, TODAY = "2026-11-28", "2026-12-17"
DECISION = {
    "outcome": "approve_with_conditions",
    "text": "Hold the simulated exposure while the funded total stays {{case.total_funded}} $m.",
    "conditions": [{"text": "Rebuild the case study before any change.",
                    "test": "`aegis deliver case-study --cik 1124198 --as-of 2026-11-28`",
                    "pass": "the funded total stays {{case.total_funded}} $m", "answers": ["E1"]}],
}  # fmt: skip
OPINIONS = {
    "credit_officer": "**Fact.** The watch flag is {{case.watch}} (D-164).\n",
    "equity_analyst": "**Judgment.** Hold it while the funded total stays {{case.total_funded}} $m.\n",
    "treasury": "**Fact.** The exposure is simulated (D-165).\n",
    "validator": "**Judgment.** The figures check; the opinions are argued, not proven (D-177).\n",
}


def make(tmp_path, monkeypatch, cik=ON, withhold=False, sign=True):
    monkeypatch.setattr(runrecord, "code_version", lambda: {"state": "clean", "commit": "a" * 40})
    monkeypatch.setattr(core, "today_utc", lambda: TODAY)
    log = _log(tmp_path)
    built = case.build(log, cik, CUT, built="2026-12-15")
    draft = tmp_path / "case"
    draft.mkdir()
    (draft / case.FILE).write_text(built.text)
    (draft / "manifest.json").write_text(json.dumps({"kind": case.KIND, "file": case.FILE, **built.manifest},
                                                    indent=2, sort_keys=True) + "\n")  # fmt: skip
    pack = tmp_path / "pack"
    pack.mkdir()
    decision = json.loads(json.dumps(DECISION).replace("1124198", str(cik)))
    record = {
        "cik": cik, "issuer": "an M4 issuer", "cutoff": CUT, "decision": decision,
        "sources": [{"name": "case", "folder": str(draft), "manifest_sha256": sha(draft / "manifest.json")}],
        "roles": [{"role": r, "author": "Codex" if r == "validator" else "Claude", "stance": "support",
                   "conditions": []} for r in committee.ROLES],
        "dissent": [],
        "stamp": core.stamp_of(CUT, [(f["command"], CUT) for f in built.manifest["figures"]], "2026-12-16"),
    }  # fmt: skip
    record["roles"][1].update(stance="support_with_conditions", conditions=[
        {"id": "E1", "text": "Keep the funded total at {{case.total_funded}} $m.", "met": True}])  # fmt: skip
    if withhold:
        record["roles"][2]["stance"] = "withhold"
        record["dissent"] = [{"role": "treasury", "reason": "The data cannot support a view on funding (D-194)."}]
    write(pack, record, OPINIONS)
    ids = committee.known()
    verify = lambda f: cli._deliverable(f, log)[2]  # noqa: E731
    if sign:
        assert committee.check(pack, verify, ids, log=log, today=TODAY).problems == []
        assert committee.approve(pack, committee.pack_sha256(pack), verify, ids, log=log, today=TODAY) == []
        committee.log_decision(pack, verify, ids, log=log, today=TODAY,
                               now=datetime(2026, 12, 17, 9, 0, tzinfo=UTC))  # fmt: skip
    return types.SimpleNamespace(pack=pack, log=log, verify=verify, ids=ids, draft=draft, built=built)


def test_the_final_case_study_is_the_case_study_plus_the_decision(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch)
    b = final.build(env.pack, env.log, env.verify, env.ids, built=TODAY, today=TODAY, kind=final.CASE)
    m = {"kind": "final-case-study", "file": "final_case_study.md", **b.manifest}
    assert final.check(m, b.text, env.log, env.verify, env.ids, today=TODAY) == []
    assert "# Final case study, FLUOR CORP" in b.text and "Its outcome is `approve_with_conditions`" in b.text
    assert "gives this\nissuer in the M4 book (D-165, D-194)" in b.text and "Hershey" not in b.text
    assert "It passes when the funded total stays 490.4 $m." in b.text
    assert "| Total | 632.4 | 490.4 | 142.0 | |" in b.text and "| committee decision | 2026-11-28 |" in b.text
    assert m["draft"] == str(env.draft) and m["draft_manifest_sha256"] == sha(env.draft / "manifest.json")
    assert m["stamp"]["basis"] == ["committee record, no filing", "own-year 10-K as filed", "simulated, no filing"]
    draft = {x["command"]: x["entry_id"] for x in env.built.manifest["entries"]}
    assert all(draft[x["command"]] == x["entry_id"] for x in m["entries"] if x["command"] in draft)


@pytest.mark.parametrize(("cik", "facilities"), [(ON, ("term_loan", "revolver", "bond")), (OFF, ("revolver",))])
def test_the_final_template_is_the_case_studys_plus_listed_edits(cik, facilities):
    k = final._case_final({"cik": cik, "fiscal_year_end": FYE[cik], "facilities": list(facilities)})
    assert final.reverse(k.template, k.edits) == k.m3 == case.template_and_figs(case.Spec(cik, FYE[cik],
                                                                                          facilities))[0]  # fmt: skip
    assert core.stray_digits(k.template) == [] and final.MARK in k.template
    assert final.label_problems(k.template.replace(final.MARK, "**Judgment.** Hold it."), committee.known()) == []
    assert len(k.figs) == len(case.template_and_figs(case.Spec(cik, FYE[cik], facilities))[1]) + 8


def test_an_unresolved_withhold_blocks_the_final(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, withhold=True, sign=False)
    refused = committee.approve(env.pack, committee.pack_sha256(env.pack), env.verify, env.ids, log=env.log,
                                today=TODAY)  # fmt: skip
    assert any("an unresolved withhold blocks sign-off (D-181)" in r for r in refused)
    with pytest.raises(committee.Refused, match="the pack is not final"):
        final.build(env.pack, env.log, env.verify, env.ids, built=TODAY, today=TODAY, kind=final.CASE)


def test_a_case_study_pack_names_its_final_and_no_other(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch, cik=OFF)
    record = json.loads((env.pack / "record.json").read_text())
    manifests = {"case": json.loads((env.draft / "manifest.json").read_text())}
    assert final.clashes(record, manifests) == ([], ["final-case-study"])
    with pytest.raises(committee.Refused, match="pins no credit memo"):
        final.build(env.pack, env.log, env.verify, env.ids, built=TODAY, today=TODAY)


def test_the_final_case_study_refuses_a_broken_draft_manifest(tmp_path, monkeypatch):
    env = make(tmp_path, monkeypatch)
    record = json.loads((env.pack / "record.json").read_text())
    broken = json.loads((env.draft / "manifest.json").read_text())
    del broken["facilities"]
    with pytest.raises(committee.Refused, match="manifest cannot fix its template"):
        final._plan(final.CASE, {"case": broken}, committee.decision_body(record), CUT)
    assert final._figs_of(broken) == ()


def test_the_cli_builds_and_checks_the_final_case_study(tmp_path, monkeypatch, capsys):
    env = make(tmp_path, monkeypatch)
    out = tmp_path / "out"
    assert cli.main(["deliver", "final-case-study", "--pack", str(env.pack), "--log", str(env.log),
                     "--out-root", str(out)]) == 0  # fmt: skip
    (folder,) = out.iterdir()
    assert cli.main(["deliver", "check", "--folder", str(folder), "--log", str(env.log)]) == 0
    assert "0 problems" in capsys.readouterr().out
    assert NOV.isoformat() == CUT


def test_apples_approved_final_is_built_from_the_signed_pack():
    """Apple's final case study, approved by Guohuan (D-204): built from clean commit 1a906fb on the signed pack and its
    logged decision d3cfa5899b25, from the approved case study, whose manifest it pins; its text the one hashed;
    `aegis deliver check` repeats the chain against the local run log."""
    import hashlib
    from pathlib import Path

    base = Path("docs/deliverables/aapl/2026-11-28/final_case_study")
    raw = (base / "manifest.json").read_bytes()
    m = json.loads(raw)
    text = (base / m["file"]).read_text()
    signed = json.loads(Path("docs/committee/aapl/2026-11-28/approval.json").read_text())
    assert hashlib.sha256(raw).hexdigest() == "ec0d509b3bd861358cdb5e2748a1019f2274010541cc154c2142a6344398ec73"
    assert (m["kind"], m["file"], m["cik"], m["as_of"], m["allow_dirty"]) == (
        final.CASE.kind, final.CASE.file, OFF, "2026-11-28", False)  # fmt: skip
    assert m["code"] == {"commit": "1a906fbdcb52a581633aa58a87eaf9db193bc710", "dirty_paths": [], "state": "clean"}
    assert (m["pack"], m["pack_sha256"]) == ("docs/committee/aapl/2026-11-28", signed["pack_sha256"])
    assert m["decision_entry"].startswith("d3cfa5899b25") and len(m["entries"]) == 4
    assert m["draft"] == "docs/deliverables/aapl/2026-11-28/case_study"
    assert m["draft_manifest_sha256"] == hashlib.sha256((Path(m["draft"]) / "manifest.json").read_bytes()).hexdigest()
    assert m["text_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert text.startswith("*Stamp v1: built 2026-12-17 (UTC);") and "# Final case study, APPLE INC" in text
    assert "## The committee's decision" in text and "`approve_with_conditions`" in text
