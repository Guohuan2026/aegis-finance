"""The executive presentation (M5 slice 4a; D-177 AAE4, D-205 AAV): a deck on synthetic approved deliverables, each
source bound to its issuer, kind and manifest hash; finality claims checked against the packs; labels, typed numbers,
cited ids and each slide's warnings; the stamp from every source; and the exact check."""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import asdict
from pathlib import Path

import pytest
from public_copy import needs_the_price_reports
from test_case import OFF, ON
from test_final import sha
from test_final_case import CUT, TODAY, make

from aegis import cli, runrecord
from aegis.deliver import committee, final, presentation
from aegis.deliver.presentation import Binding, Finality, Spec

TEMPLATE = (
    "# Where the case stands\n\n"
    "**Fact.** The watch flag is {{case.watch}}; G4 failed on the eligible count, so nothing here is a gate result "
    "(D-164).\n\n"
    "**Judgment.** The committee's outcome is the one the final records (D-196)."
    + presentation.SLIDE
    + "# The simulated exposure\n\n"
    "**Fact.** SIMULATED, not a real position: the funded total is {{case.total_funded}} $m, and G4 failed (D-165).\n\n"
    "**Fact.** The final quotes the same total, {{final.total_funded}} $m (D-196)."
    + presentation.SLIDE
    + "# Limits\n\n"
    "- **Fact.** The book is simulated (L128).\n"
    "- **Fact.** An unsigned pack yields no final (D-181, L143).\n"
)


def deck(tmp_path, monkeypatch, template=TEMPLATE, cik=ON, claims=None):
    """A signed synthetic pack and its final; an unsigned copy of the pack; the spec binding both deliverables."""
    env = make(tmp_path, monkeypatch)
    b = final.build(env.pack, env.log, env.verify, env.ids, built=TODAY, today=TODAY, kind=final.CASE)
    out = tmp_path / "final"
    out.mkdir()
    (out / final.CASE.file).write_text(b.text)
    manifest = {"kind": final.CASE.kind, "file": final.CASE.file, "code": runrecord.code_version(), **b.manifest}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    unsigned = tmp_path / "unsigned"
    shutil.copytree(env.pack, unsigned)
    (unsigned / committee.APPROVAL).unlink()
    sources = (Binding("case", cik, "case-study", str(env.draft), sha(env.draft / "manifest.json")),
               Binding("final", ON, final.CASE.kind, str(out), sha(out / "manifest.json")))  # fmt: skip
    packs = claims or (Finality(ON, str(env.pack), True), Finality(ON, str(unsigned), False))
    check_pack = lambda f: committee.check(f, env.verify, env.ids, log=env.log, today=TODAY)  # noqa: E731
    return env, Spec(template, sources, packs), check_pack, unsigned


def built(tmp_path, monkeypatch, **kw):
    env, spec, check_pack, unsigned = deck(tmp_path, monkeypatch, **kw)
    b = presentation.build(spec, CUT, env.verify, env.ids, check_pack, TODAY)
    return env, spec, check_pack, unsigned, b


def test_the_deck_builds_from_approved_deliverables_and_checks(tmp_path, monkeypatch):
    env, spec, check_pack, _, b = built(tmp_path, monkeypatch)
    m = {"kind": presentation.KIND, "file": presentation.FILE, **b.manifest}
    assert presentation.check(m, b.text, spec, env.verify, env.ids, check_pack, today=TODAY) == []
    assert b.text.startswith("*Stamp v1: built 2026-12-17 (UTC);") and "the funded total is 490.4 $m" in b.text
    assert b.text.count("\n\n---\n\n") == 2 and "{{" not in b.text
    assert m["stamp"]["basis"] == ["committee record, no filing", "own-year 10-K as filed", "simulated, no filing"]
    assert m["stamp"]["source_cutoffs"] == [CUT]
    assert [f["key"] for f in m["figures"]] == ["case.total_funded", "case.watch", "final.total_funded"]
    assert [s["name"] for s in m["sources"]] == ["case", "final"] and len(m["packs"]) == 2


def test_a_swapped_issuer_or_kind_is_refused(tmp_path, monkeypatch):
    env, spec, check_pack, _ = deck(tmp_path, monkeypatch, cik=OFF)
    with pytest.raises(ValueError, match="source case: is a case-study for CIK 1124198 at 2026-11-28, not a "
                                         "case-study for CIK 320193"):  # fmt: skip
        presentation.build(spec, CUT, env.verify, env.ids, check_pack, TODAY)
    swapped = Spec(spec.template, (spec.sources[0], Binding("final", ON, "case-study", spec.sources[1].folder,
                                                            spec.sources[1].manifest_sha256)), spec.packs)  # fmt: skip
    with pytest.raises(ValueError, match="source final: is a final-case-study"):
        presentation.build(swapped, CUT, env.verify, env.ids, check_pack, TODAY)


def test_an_altered_source_is_refused(tmp_path, monkeypatch):
    env, spec, check_pack, _ = deck(tmp_path, monkeypatch)
    text = env.draft / "case_study.md"
    text.write_text(text.read_text().replace("490.4", "409.4", 1))
    with pytest.raises(ValueError, match="source case: "):
        presentation.build(spec, CUT, env.verify, env.ids, check_pack, TODAY)
    (env.draft / "manifest.json").write_text((env.draft / "manifest.json").read_text() + " ")
    with pytest.raises(ValueError, match="source case: its manifest is not the approved one the deck binds"):
        presentation.build(spec, CUT, env.verify, env.ids, check_pack, TODAY)


@pytest.mark.parametrize("which", [0, 1])
def test_a_false_finality_claim_is_refused(tmp_path, monkeypatch, which):
    env, spec, check_pack, _ = deck(tmp_path, monkeypatch)
    p = spec.packs[which]
    wrong = Spec(spec.template, spec.sources, (Finality(p.cik, p.pack, not p.final),))
    with pytest.raises(ValueError, match=r"the deck calls it (final|not final), but its check finds it"):
        presentation.build(wrong, CUT, env.verify, env.ids, check_pack, TODAY)
    other = Spec(spec.template, spec.sources, (Finality(OFF, p.pack, p.final),))
    with pytest.raises(ValueError, match="is for CIK 1124198, not CIK 320193"):
        presentation.build(other, CUT, env.verify, env.ids, check_pack, TODAY)


@pytest.mark.parametrize(("edit", "message"), [
    (("SIMULATED, not a real position: ", ""), "slide 2 quotes a simulated figure without the warning 'SIMULATED'"),
    (("; G4 failed on the eligible count, so nothing here is a gate result", ""),
     "slide 1 quotes an M4 universe entry without the warning 'G4 failed'"),
    (("(L128)", "(L999)"), "cites L999, which LIMITATIONS.md does not record"),
    (("- **Fact.** The book", "- The book"), "slide 3: statement 1 does not start with a label"),
    (("the funded total is", "the funded total, up 12%, is"), "types numbers outside quotes and references: 12%"),
    (("{{final.total_funded}}", "{{final.nothing}}"), "quotes final.nothing, which no bound source"),
])  # fmt: skip
def test_the_slides_follow_the_rules(tmp_path, monkeypatch, edit, message):
    env, spec, check_pack, _ = deck(tmp_path, monkeypatch, template=TEMPLATE.replace(*edit))
    with pytest.raises(ValueError, match=message.replace("(", r"\(").replace(")", r"\)").replace("{", r"\{")):
        presentation.build(spec, CUT, env.verify, env.ids, check_pack, TODAY)


def test_the_check_finds_an_omitted_cutoff_an_edit_and_a_rebound_source(tmp_path, monkeypatch):
    env, spec, check_pack, _, b = built(tmp_path, monkeypatch)

    def problems(m, text=b.text):
        return presentation.check(m, text, spec, env.verify, env.ids, check_pack, today=TODAY)

    m = json.loads(json.dumps(b.manifest))
    m["stamp"]["source_cutoffs"] = []
    assert problems(m) == ["the stamp's source_cutoffs is [], not ['2026-11-28']"]
    edited = b.text.replace("490.4", "409.4", 1)
    found = problems(json.loads(json.dumps(b.manifest)), edited)
    assert found[0].startswith("the text is not the spec rendered from the bound sources: line ")
    assert found[1] == "the manifest's text hash is not the text's"
    m = json.loads(json.dumps(b.manifest))
    m["sources"][0]["cik"] = OFF
    assert problems(m) == ["the manifest's sources are not the ones the spec binds"]
    m = json.loads(json.dumps(b.manifest))
    m["packs"][1]["final"] = True
    assert problems(m) == ["the manifest's finality claims are not the spec's"]


@needs_the_price_reports
def test_the_m5_deck_binds_the_approved_deliverables_and_follows_the_rules():
    """The real deck (D-207): each source is the approved deliverable whose manifest it pins, for its issuer and kind;
    each finality claim matches the pack's approval file; every slide passes the template rules on the approved
    figures. The sources' own exact checks and the packs' checks run against the local run log in `aegis deliver
    check`."""
    spec = presentation.M5
    manifests = {}
    for b in spec.sources:
        raw = (Path(b.folder) / "manifest.json").read_bytes()
        assert sha(Path(b.folder) / "manifest.json") == b.manifest_sha256
        manifests[b.name] = m = json.loads(raw)
        assert (m["kind"], m["cik"], m["as_of"]) == (b.kind, b.cik, presentation.CUTOFF)
    quotes = {n: {f["key"]: f["shown"] for f in m["figures"]} for n, m in manifests.items()}
    assert presentation._slides(spec, quotes, presentation._figures(manifests), committee.known()) == []
    for p in spec.packs:
        assert json.loads((Path(p.pack) / committee.RECORD).read_text())["cik"] == p.cik
        assert (Path(p.pack) / committee.APPROVAL).exists() == p.final
    assert [p.final for p in spec.packs] == [True, True, False] and spec.packs[2].cik == ON
    assert spec.template.count(presentation.SLIDE) == 7


def test_the_cli_builds_and_checks_the_deck(tmp_path, monkeypatch, capsys):
    env, spec, _, _ = deck(tmp_path, monkeypatch)
    monkeypatch.setattr(presentation, "M5", spec)
    out = tmp_path / "out"
    assert cli.main(["deliver", "presentation", "--as-of", "2026-11-29", "--log", str(env.log)]) == cli.EXIT_NOT_FOUND
    assert cli.main(["deliver", "presentation", "--as-of", CUT, "--log", str(env.log), "--out-root", str(out)]) == 0
    (folder,) = out.iterdir()
    assert cli.main(["deliver", "check", "--folder", str(folder), "--log", str(env.log)]) == 0
    assert "3 figures, 0 problems" in capsys.readouterr().out
    (folder / presentation.FILE).write_text((folder / presentation.FILE).read_text().replace("490.4", "409.4", 1))
    assert cli.main(["deliver", "check", "--folder", str(folder), "--log", str(env.log)]) == cli.EXIT_QA_FAILED


@needs_the_price_reports
def test_the_approved_m5_deck_is_pinned():
    """The M5 deck, approved by Guohuan (D-208): built from clean commit 344e77a on the four approved deliverables
    and the three packs `presentation.M5` binds; its text the one its manifest hashes. `aegis deliver check` repeats
    it against the local run log."""
    base = Path("docs/deliverables/m5/2026-11-28/presentation")
    raw = (base / "manifest.json").read_bytes()
    m = json.loads(raw)
    text = (base / m["file"]).read_text()
    assert hashlib.sha256(raw).hexdigest() == "118e3b55532eb354949b44a0847aaa99893b2140525f46efeb7dc7b5f5e89100"
    assert (m["kind"], m["file"], m["as_of"], m["allow_dirty"]) == ("presentation", "presentation.md", CUT, False)
    assert m["code"] == {"commit": "344e77ad3cef9a5121d7007fe61a0a804961df1a", "dirty_paths": [], "state": "clean"}
    spec = presentation.M5
    assert m["sources"] == [asdict(b) for b in spec.sources] and m["packs"] == [asdict(p) for p in spec.packs]
    assert m["template_sha256"] == hashlib.sha256(spec.template.encode()).hexdigest()
    assert m["text_sha256"] == hashlib.sha256(text.encode()).hexdigest() and len(m["figures"]) == 40
    assert m["stamp"]["source_cutoffs"] == ["2026-11-27", CUT] and text.startswith("*Stamp v1: built 2026-12-18 (UTC);")
    assert text.count(presentation.SLIDE) == 7 and "# Fluor: declined, and blocked" in text
