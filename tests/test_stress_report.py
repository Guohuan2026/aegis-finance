"""The stress report: the approved stress demo, stamped and labelled (M5 slice 5a; D-209, D-210)."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from aegis import cli
from aegis.deliver import committee, final, stress
from aegis.deliver import stress_report as sr

REAL_LOG = Path("outputs/run_log.jsonl")
local = pytest.mark.skipif(not REAL_LOG.exists(), reason="the run log is local data (outputs/ is not committed)")


def test_the_report_is_the_approved_demo_labelled():
    """The edits undo exactly to the approved demo's template; every statement is labelled and cites what its label
    needs; no number is typed; the figures are the demo's own."""
    assert final.reverse(sr.TEMPLATE, sr.EDITS) == stress.TEMPLATE
    assert final.label_problems(sr.TEMPLATE, committee.known()) == []
    assert committee.stray(sr.TEMPLATE) == [] and sr.FIGS == stress.FIGS
    assert sr.TEMPLATE.startswith("# Stress report, The Hershey Company") and "DRAFT" not in sr.TEMPLATE
    for words in ("L138", "later liquidity headroom entry", "(D-189, D-191)"):
        assert words in sr.TEMPLATE


def test_the_report_is_bound_to_the_approved_demo(tmp_path, monkeypatch):
    """Another demo manifest, or one that pins two entries for one command and cutoff, is refused."""
    draft = tmp_path / sr.DRAFT
    draft.mkdir(parents=True)
    raw = (Path(sr.DRAFT) / "manifest.json").read_bytes()
    (draft / "manifest.json").write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="is not the approved one"):
        sr._draft(tmp_path)
    m = json.loads(raw)
    m["figures"][1] = {**m["figures"][1], "entry_id": "0" * 64}
    (draft / "manifest.json").write_text(json.dumps(m))
    monkeypatch.setattr(sr, "DRAFT_SHA256", hashlib.sha256((draft / "manifest.json").read_bytes()).hexdigest())
    with pytest.raises(ValueError, match="pins two entries for liquidity headroom"):
        sr._draft(tmp_path)


@local
def test_the_report_builds_from_the_demos_pins_and_checks():
    b = sr.build(REAL_LOG, committee.known(), built="2026-12-18")
    m = {"kind": sr.KIND, "file": sr.FILE, **b.manifest}
    draft = json.loads((Path(sr.DRAFT) / "manifest.json").read_text())
    assert {u["entry_id"] for u in m["figures"]} == {u["entry_id"] for u in draft["figures"]}
    assert [u["shown"] for u in m["figures"]] == [u["shown"] for u in draft["figures"]]
    assert m["stamp"]["source_cutoffs"] == ["2026-11-28"] and b.text.startswith("*Stamp v1: built 2026-12-18 (UTC);")
    ids = committee.known()
    assert sr.check(m, b.text, REAL_LOG, ids) == []
    assert any("draft_manifest_sha256" in p for p in sr.check({**m, "draft_manifest_sha256": "0" * 64}, b.text,
                                                              REAL_LOG, ids))  # fmt: skip
    assert any("allow_dirty" in p for p in sr.check({**m, "allow_dirty": True}, b.text, REAL_LOG, ids))
    swap = {**m["figures"][3], "entry_id": "f9a40e24073f" + m["figures"][3]["entry_id"][12:]}
    other = [*m["figures"][:3], swap, *m["figures"][4:]]
    assert any("the one the approved demo pins" in p for p in sr.check({**m, "figures": other}, b.text, REAL_LOG, ids))
    assert any("text has changed" in p for p in sr.check(m, b.text.replace("Stress report", "Stress note"), REAL_LOG,
                                                         ids))  # fmt: skip


@local
def test_the_cli_builds_and_checks_the_report(tmp_path, capsys):
    out = tmp_path / "out"
    assert cli.main(["deliver", "stress-report", "--out-root", str(out)]) == 0
    (folder,) = out.iterdir()
    assert cli.main(["deliver", "check", "--folder", str(folder)]) == 0
    assert "142 figures, 0 problems" in capsys.readouterr().out
    copy = tmp_path / "copy"
    shutil.copytree(folder, copy)
    (copy / sr.FILE).write_text((copy / sr.FILE).read_text().replace("Shortfall", "Short", 1))
    assert cli.main(["deliver", "check", "--folder", str(copy)]) == cli.EXIT_QA_FAILED
    rebound = tmp_path / "rebound"
    shutil.copytree(folder, rebound)
    m = json.loads((rebound / "manifest.json").read_text())
    (rebound / "manifest.json").write_text(json.dumps({**m, "draft_manifest_sha256": "0" * 64}))
    assert cli.main(["deliver", "check", "--folder", str(rebound)]) == cli.EXIT_QA_FAILED


@local
def test_the_signed_hershey_pack_still_checks_and_names_no_stress_final():
    """The report sits outside the committee's finals, so the signed pack and its finals are untouched (D-210)."""
    verify = lambda f: cli._deliverable(f, REAL_LOG)[2]  # noqa: E731
    r = committee.check(Path("docs/committee/hsy/2026-11-28"), verify, committee.known(), log=REAL_LOG)
    assert r.problems == [] and r.final and r.finals == ("final-memo", "final-valuation")
    assert sr.KIND not in final.FINALS


def test_the_approved_stress_report_is_pinned():
    """The stress report, approved by Guohuan (D-211): built from clean commit f51f303 on exactly the entries the
    approved demo pins; its text the one its manifest hashes. `aegis deliver check` repeats it against the local run
    log."""
    base = Path("docs/deliverables/hsy/2026-11-28/stress_report")
    raw = (base / "manifest.json").read_bytes()
    m = json.loads(raw)
    text = (base / m["file"]).read_text()
    assert hashlib.sha256(raw).hexdigest() == "bba7b902e19c29685ba03e20821bbc1306dcdf967b714ccb57f5910ed7ba2c72"
    assert (m["kind"], m["file"], m["cik"], m["as_of"], m["allow_dirty"]) == (
        sr.KIND,
        sr.FILE,
        47111,
        "2026-11-28",
        False,
    )
    assert m["code"] == {"commit": "f51f30305bcf28d8a50b134dfba61aee1f1c5467", "dirty_paths": [], "state": "clean"}
    assert (m["draft"], m["draft_manifest_sha256"]) == (sr.DRAFT, sr.DRAFT_SHA256)
    draft = json.loads((Path(sr.DRAFT) / "manifest.json").read_text())
    assert [(u["entry_id"], u["shown"]) for u in m["figures"]] == [
        (u["entry_id"], u["shown"]) for u in draft["figures"]
    ]
    assert m["template_sha256"] == hashlib.sha256(sr.TEMPLATE.encode()).hexdigest()
    assert m["text_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert text.startswith("*Stamp v1: built 2026-12-18 (UTC);") and "# Stress report, The Hershey Company" in text
