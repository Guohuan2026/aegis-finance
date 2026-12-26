"""The deliverables' generator core and the credit memo template (M3 increment 10, slice 10b; D-119); the exact
check (M5 slice 1a; D-178); the stamp (M5 slice 1b-ii; D-180)."""

from __future__ import annotations

import hashlib
import json
import types
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from public_copy import needs_the_price_reports

from aegis import cli, runlog, runrecord
from aegis.deliver import case, core, exposure, final, memo, presentation, stress, stress_report, valuation
from aegis.deliver.core import ONLY, Fig
from aegis.treasury import headroom

WHEN = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
NOV = date(2026, 11, 28)


@pytest.fixture
def clean(monkeypatch):
    state = {"state": "clean", "commit": "a" * 40}
    monkeypatch.setattr(runrecord, "code_version", lambda: dict(state))
    return state


def evidence(log, command, result, cik=47111, as_of=NOV):
    return runlog.evidence(command, cik, as_of, {}, {}, result, log=log, now=WHEN)


RESULT = {"ltm": {"ratio": "12.25000971", "pti_usd": "2521444000.000000", "when": "2026-09-27",
                  "ratios": [{"metric_id": "debt_to_ebitda", "value": 1.6624}, {"metric_id": "cfo", "value": 0.5}],
                  "year": 2028}}  # fmt: skip
FIGS = (Fig("ratio", "credit ltm", ("ltm", "ratio"), "x", "LTM", digits=2),
        Fig("pti", "credit ltm", ("ltm", "pti_usd"), "$m from $", "LTM"),
        Fig("lev", "credit ltm", ("ltm", "ratios", {"metric_id": "debt_to_ebitda"}, "value"), "x", "LTM", digits=2),
        Fig("cfo", "credit ltm", ("ltm", "ratios", {"metric_id": "cfo"}, "value"), "%", "LTM", digits=0),
        Fig("when", "credit ltm", ("ltm", "when"), "date", "test date"),
        Fig("year", "credit ltm", ("ltm", "year"), "year", "forecast"))  # fmt: skip
TEMPLATE = "At {{when}}: {{ratio}} on {{pti}} $m; leverage {{lev}}, CFO/debt {{cfo}}, in {{year}}.\n"


def test_show_formats_each_unit_and_refuses_a_missing_value():
    assert core.show("2521444000.000000", "$m from $") == "2,521.4"
    assert (
        core.show(1.25, "x") == "1.2x"
        and core.show(1234.56, "$m") == "1,234.6"
        and core.show(Decimal("12.25001"), "x", 2) == "12.25x"
    )
    assert core.show(0.8367, "%", 0) == "84%" and core.show(174.584, "$ a share") == "$174.58"
    assert core.show(12000.8, "bp") == "12,001 bp" and core.show(2.6667, "score") == "2.7"
    assert core.show(2028, "year") == "FY2028" and core.show("2026-09-27", "date") == "2026-09-27"
    assert core.show(0.0062582, "pt", 2) == "+0.63 pt" and core.show(-0.02, "pt", 0) == "-2 pt"
    assert core.show(201509579, "count") == "201,509,579" and core.show(True, "flag") == "yes"
    assert core.show(False, "flag") == "no"
    assert core.show(-4279.43, "$m change") == "-4,279.4" and core.show(3.1288, "x change", 2) == "+3.13x"
    assert core.show(0.0, "$m change") == "+0.0" and core.show(None, "$m change", missing="n.a.") == "n.a."
    assert core.show(None, "x", 2, "none") == "none" and core.show(1.5, "x", 2, "none") == "1.50x"
    bad = (
        (None, "$m", "not a number"),
        (True, "x", "not a number"),
        ("n.a.", "$m", "not a number"),
        ("", "text", "not a text"),
        (3, "date", "not a date"),
        ("2028", "year", "fiscal year"),
        (True, "year", "fiscal year"),
        (1.0, "furlongs", "unknown unit"),
        (1, "flag", "not a flag"),
        (True, "count", "not a count"),
        (6.0, "count", "not a count"),
        (None, "pt", "not a number"),
        (None, "$m change", "not a number"),
        ("", "text", "not a text"),
    )
    for raw, unit, message in bad:
        with pytest.raises(ValueError, match=message):
            core.show(raw, unit)


def test_walk_follows_keys_indexes_and_selectors():
    r = {"a": [{"k": "x", "v": 1}, {"k": "y", "v": 2}, {"k": "y", "v": 3}]}
    assert core.walk(r, ("a", {"k": "x"}, "v")) == 1 and core.walk(r, ("a", -1, "v")) == 3
    assert core.walk({"p": {"0.0063": [0.04, 0.05]}}, ("p", ONLY, 1)) == 0.05
    for path, message in ((("a", ONLY), "needs a dict with one entry"),
                          (("a", 0, ONLY), "needs a dict with one entry, not 2"),
                          (("a", {"k": "y"}), "matches 2 items"), (("a", {"k": "z"}), "matches 0 items"),
                          (("a", 3), "no item 3"), (("b",), "no field 'b'"), (("a", 0, "v", "w"), "no field"),
                          (({"k": "x"},), "selects from a list")):  # fmt: skip
        with pytest.raises(ValueError, match=message):
            core.walk(r, path)


def test_sources_take_the_latest_clean_successful_entry(tmp_path, clean):
    log = tmp_path / "log.jsonl"
    evidence(log, "credit ltm", {"exit": 0, "v": 1})
    latest = evidence(log, "credit ltm", {"exit": 0, "v": 2})
    evidence(log, "credit ltm", {"exit": 2, "v": 3})  # a failing check is never quoted
    evidence(log, "credit ltm", {"exit": 0, "v": 4}, cik=1)  # another company
    evidence(log, "credit ltm", {"exit": 0, "v": 5}, as_of=date(2026, 11, 27))  # another cutoff
    clean["state"] = "dirty"
    dirty = evidence(log, "credit ltm", {"exit": 0, "v": 6})
    s = core.sources(log, 47111, "2026-11-28")
    assert s["credit ltm"].entry_id == latest and s["credit ltm"].result["v"] == 2
    assert core.sources(log, 47111, "2026-11-28", allow_dirty=True)["credit ltm"].entry_id == dirty


def test_sources_join_a_shown_valuation_and_skip_a_failed_one(tmp_path, clean):
    log = tmp_path / "log.jsonl"
    lines = [{"event": "started", "entry_id": "s1" * 6, "command": "value bridge", "cik": 47111,
              "as_of": "2026-11-28", "code": {"state": "clean", "commit": "a"}},
             {"event": "finished", "entry_id": "s1" * 6, "outcome": "shown", "result": {"x": 1},
              "result_sha256": runlog.result_hash({"x": 1})},
             {"event": "started", "entry_id": "s2" * 6, "command": "value bridge", "cik": 47111,
              "as_of": "2026-11-28", "code": {"state": "clean", "commit": "a"}},
             {"event": "finished", "entry_id": "s2" * 6, "outcome": "failed", "error": "boom"}]  # fmt: skip
    log.write_text("".join(json.dumps(x) + "\n" for x in lines))
    s = core.sources(log, 47111, "2026-11-28")["value bridge"]
    assert (s.entry_id, s.result) == ("s1" * 6, {"x": 1})


def test_build_fills_every_figure_and_records_it(tmp_path, clean):
    log = tmp_path / "log.jsonl"
    eid = evidence(log, "credit ltm", {"exit": 0, **RESULT})
    b = core.build(TEMPLATE, FIGS, log, 47111, "2026-11-28", built="2026-12-15")
    assert b.text.startswith(
        "*Stamp v1: built 2026-12-15 (UTC); filing basis as_of:2026-11-28; as of 2026-11-28; "
        "source cutoffs 2026-11-28.*\n\n"
        "At 2026-09-27: 12.25x on 2,521.4 $m; leverage 1.66x, CFO/debt 50%, in FY2028.\n"
    )
    assert b.manifest["stamp"] == {
        "version": 1,
        "built": "2026-12-15",
        "basis": ["as_of:2026-11-28"],
        "as_of": "2026-11-28",
        "source_cutoffs": ["2026-11-28"],
    }
    sha = runlog.read_log(log)[0]["result_sha256"]
    assert f"| credit ltm | 2026-11-28 | {eid[:12]} | aaaaaaa | {sha[:12]} |" in b.text and "## Sources" in b.text
    lev = next(u for u in b.manifest["figures"] if u["key"] == "lev")
    assert lev == {"key": "lev", "entry_id": eid, "command": "credit ltm", "digits": 2, "unit": "x", "period": "LTM",
                   "path": ["ltm", "ratios", {"metric_id": "debt_to_ebitda"}, "value"], "scenario": "base",
                   "as_of": "2026-11-28", "code": "a" * 40, "result_sha256": sha, "raw": "1.6624",
                   "shown": "1.66x"}  # fmt: skip
    assert b.manifest["entries"] == [{"command": "credit ltm", "as_of": "2026-11-28", "entry_id": eid,
                                      "code": "a" * 40, "result_sha256": sha}]  # fmt: skip
    assert core.check(b.manifest, b.text, TEMPLATE, FIGS, log) == []


def test_build_refuses_a_template_and_figures_that_disagree(tmp_path, clean):
    log = tmp_path / "log.jsonl"
    evidence(log, "credit ltm", {"exit": 0, **RESULT})
    for template, figs, message in ((TEMPLATE + "{{other}}", FIGS, r"without a figure: \['other'\]"),
                                    (TEMPLATE.replace("{{year}}", ""), FIGS, r"never used: \['year'\]"),
                                    (TEMPLATE, (*FIGS, FIGS[0]), "defined twice"),
                                    (TEMPLATE + "{{x}}", (*FIGS, Fig("x", "credit cfads", ("a",), "$m", "p")),
                                     "no usable run log entry for 'credit cfads'"),
                                    (TEMPLATE + "{{x}}", (*FIGS, Fig("x", "credit ltm", ("ltm", "nope"), "$m", "p")),
                                     "x: no field 'nope'")):  # fmt: skip
        with pytest.raises(ValueError, match=message):
            core.build(template, figs, log, 47111, "2026-11-28")


def test_check_catches_every_kind_of_disagreement(tmp_path, clean):
    log = tmp_path / "log.jsonl"
    evidence(log, "credit ltm", {"exit": 0, **RESULT})
    b = core.build(TEMPLATE, FIGS, log, 47111, "2026-11-28")
    assert core.check(b.manifest, b.text.replace("12.25x", "12.52x"), TEMPLATE, FIGS, log) == [
        "the draft's text has changed since it was built",
        "ratio: 12.25x is not in the draft",
        "the draft is not its template rendered from the log: line 3, column 19: expected "
        "'At 2026-09-27: 12.25x on 2,521.4 $m; l', found 'At 2026-09-27: 12.52x on 2,521.4 $m; l'",
    ]
    assert core.check(b.manifest, b.text, TEMPLATE + " ", FIGS, log) == [
        "the template has changed since the draft was built",
        "the draft is not its template rendered from the log: line 4, column 1: expected ' ', found ''",
    ]
    relabelled = (Fig("ratio", "credit ltm", ("ltm", "ratio"), "x", "FY2025", digits=2), *FIGS[1:])
    assert core.check(b.manifest, b.text, TEMPLATE, relabelled, log) == [
        "ratio: its source, path, unit, period or scenario differs from the template"
    ]
    m = json.loads(json.dumps(b.manifest))
    m["figures"][1]["shown"] = "2,521.5"
    assert core.check(m, b.text, TEMPLATE, FIGS, log)[0] == "pti: the log gives 2,521.4, the draft shows 2,521.5"
    m = json.loads(json.dumps(b.manifest))
    m["figures"].pop()
    assert core.check(m, b.text, TEMPLATE, FIGS, log) == ["the manifest does not list every figure of the template"]
    log.write_text(log.read_text().replace("12.25000971", "13.25000971"))
    assert "no longer matches its hash" in core.check(b.manifest, b.text, TEMPLATE, FIGS, log)[0]


def body(text: str) -> str:
    """A draft after its stamp line (M5 slice 1b-ii; D-180)."""
    assert text.startswith("*Stamp v1: built ")
    return text.split("\n\n", 1)[1]


def forged(manifest: dict, text: str) -> dict:
    """The manifest edited to match an edited draft, as a forger would: its text hash updated (L132)."""
    m = json.loads(json.dumps(manifest))
    m["text_sha256"] = hashlib.sha256(text.encode()).hexdigest()
    return m


def test_check_renders_the_draft_again_so_a_swap_with_its_hash_updated_is_caught(tmp_path, clean):
    log = tmp_path / "log.jsonl"
    evidence(log, "credit ltm", {"exit": 0, **RESULT})
    b = core.build(TEMPLATE, FIGS, log, 47111, "2026-11-28")
    swapped = b.text.replace("12.25x", "@").replace("1.66x", "12.25x").replace("@", "1.66x")
    moved = (
        "the draft is not its template rendered from the log: line 3, column 17: expected "
        "'At 2026-09-27: 12.25x on 2,521.4 $m;', found 'At 2026-09-27: 1.66x on 2,521.4 $m; '"
    )
    assert core.check(forged(b.manifest, swapped), swapped, TEMPLATE, FIGS, log) == [moved]
    m = forged(b.manifest, swapped)  # the two values swapped in the manifest as well
    ratio, lev = m["figures"][0], m["figures"][2]
    ratio["raw"], ratio["shown"], lev["raw"], lev["shown"] = lev["raw"], lev["shown"], ratio["raw"], ratio["shown"]
    assert core.check(m, swapped, TEMPLATE, FIGS, log) == [
        "ratio: the log gives 12.25x, the draft shows 1.66x",
        "lev: the log gives 1.66x, the draft shows 12.25x",
        moved,
    ]


def test_check_refuses_an_entry_from_another_company_cutoff_or_command(tmp_path, clean):
    log = tmp_path / "log.jsonl"
    evidence(log, "credit ltm", {"exit": 0, **RESULT})
    b = core.build(TEMPLATE, FIGS, log, 47111, "2026-11-28")
    other = {"exit": 0, "ltm": dict(RESULT["ltm"], ratio="3.5")}
    text = b.text.replace("12.25x", "3.50x")  # the forged draft shows the other entry's value, hash updated
    for kwargs, command, why in (({"cik": 1}, "credit ltm", "is for CIK 1, not 47111"),
                                 ({"as_of": date(2026, 11, 27)}, "credit ltm", "has cutoff 2026-11-27, not 2026-11-28"),
                                 ({}, "credit metrics", "is from 'credit metrics', not 'credit ltm'")):  # fmt: skip
        eid = evidence(log, command, other, **kwargs)
        m = forged(b.manifest, text)
        m["figures"][0].update(entry_id=eid, raw="3.5", shown="3.50x")
        assert core.check(m, text, TEMPLATE, FIGS, log) == [f"ratio: entry {eid[:12]} {why}"]


def test_check_refuses_a_failed_or_dirty_entry_unless_the_manifest_allows_dirty_code(tmp_path, clean):
    log = tmp_path / "log.jsonl"
    evidence(log, "credit ltm", {"exit": 0, **RESULT})
    b = core.build(TEMPLATE, FIGS, log, 47111, "2026-11-28")
    failed = evidence(log, "credit ltm", {"exit": 2, **RESULT})
    m = json.loads(json.dumps(b.manifest))
    m["figures"][0]["entry_id"] = failed
    assert core.check(m, b.text, TEMPLATE, FIGS, log) == [f"ratio: entry {failed[:12]} failed its check (exit code 2)"]
    clean["state"] = "dirty"
    dirty = evidence(log, "credit ltm", {"exit": 0, **RESULT})
    trial = core.build(TEMPLATE, FIGS, log, 47111, "2026-11-28", allow_dirty=True)
    assert trial.manifest["figures"][0]["entry_id"] == dirty
    assert core.check(trial.manifest, trial.text, TEMPLATE, FIGS, log) == []
    assert core.check(dict(trial.manifest, allow_dirty=False), trial.text, TEMPLATE, FIGS, log) == [
        f"{f.key}: entry {dirty[:12]} was made from code that was not clean" for f in FIGS
    ]


def test_check_requires_one_entry_per_command_and_cutoff(tmp_path, clean):
    log = tmp_path / "log.jsonl"
    first = evidence(log, "credit ltm", {"exit": 0, **RESULT})
    b = core.build(TEMPLATE, FIGS, log, 47111, "2026-11-28")
    again = evidence(log, "credit ltm", {"exit": 0, **RESULT})  # a later run with the same figures
    m = json.loads(json.dumps(b.manifest))
    m["figures"][1]["entry_id"] = again
    problems = core.check(m, b.text, TEMPLATE, FIGS, log)
    assert problems[:2] == ["credit ltm at 2026-11-28: its figures pin 2 entries, not one",
                            "the manifest's entries are not the ones its figures pin"]  # fmt: skip
    assert problems[2].startswith("the draft is not its template rendered from the log: line ")
    assert core.newer(b.manifest, log) == [
        f"credit ltm at 2026-11-28: newer entry {again[:12]}; the draft quotes {first[:12]}"
    ]
    assert core.check(b.manifest, b.text, TEMPLATE, FIGS, log) == []  # a later run leaves the draft checkable
    m = json.loads(json.dumps(b.manifest))
    m["entries"][0]["code"] = "b" * 40
    assert core.check(m, b.text, TEMPLATE, FIGS, log) == ["the manifest's entries are not the ones its figures pin"]
    m = json.loads(json.dumps(b.manifest))
    m["figures"].append(m["figures"][0])
    assert core.check(m, b.text, TEMPLATE, FIGS, log) == ["the manifest does not list every figure of the template"]


def test_a_draft_from_slice_10b_is_rendered_in_its_own_layout(tmp_path, clean, monkeypatch):
    log = tmp_path / "log.jsonl"
    eid = evidence(log, "credit ltm", {"exit": 0, **RESULT})
    b = core.build(TEMPLATE, FIGS, log, 47111, "2026-11-28")
    rows = [(x["command"], x["as_of"], x["entry_id"], x["code"], x["result_sha256"]) for x in b.manifest["entries"]]
    old = core.render(TEMPLATE, {u["key"]: u["shown"] for u in b.manifest["figures"]}, rows, cutoffs=False)
    sha = b.manifest["entries"][0]["result_sha256"]
    assert old.endswith(
        f"| Command | Run log entry | Code | Result SHA-256 |\n|---|---|---|---|\n"
        f"| credit ltm | {eid[:12]} | aaaaaaa | {sha[:12]} |\n"
    )  # the 10b layout (D-119)
    m = forged(b.manifest, old)
    del m["stamp"]
    for x in [*m["entries"], *m["figures"]]:
        del x["as_of"]
    no_stamp = "the draft has no stamp; only the three approved M3 drafts (D-122) may lack one"
    assert core.check(m, old, TEMPLATE, FIGS, log) == [no_stamp]  # an unstamped draft not pinned (Codex AAH3)
    monkeypatch.setattr(core, "UNSTAMPED", frozenset({core.manifest_sha256(m)}))
    assert core.check(m, old, TEMPLATE, FIGS, log) == []  # pinned by its manifest's hash, as the D-122 drafts are
    swapped = old.replace("12.25x", "@").replace("1.66x", "12.25x").replace("@", "1.66x")
    found = core.check(forged(m, swapped), swapped, TEMPLATE, FIGS, log)
    assert found[0] == no_stamp  # the forged manifest is no longer the pinned one
    assert found[1].startswith("the draft is not its template rendered from the log: line 1, column 17")


def test_check_reads_a_shown_valuation_through_its_start_line(tmp_path, clean):
    log = tmp_path / "log.jsonl"
    head = {"event": "started", "entry_id": "s1" * 6, "command": "value bridge", "cik": 47111, "as_of": "2026-11-28",
            "code": {"state": "clean", "commit": "a" * 40}}  # fmt: skip
    done = {"event": "finished", "entry_id": "s1" * 6, "outcome": "shown", "result": {"x": 1.5},
            "result_sha256": runlog.result_hash({"x": 1.5})}  # fmt: skip
    log.write_text(json.dumps(head) + "\n" + json.dumps(done) + "\n")
    figs = (Fig("x", "value bridge", ("x",), "x", "LTM"),)
    b = core.build("{{x}}", figs, log, 47111, "2026-11-28")
    assert body(b.text).startswith("1.5x\n") and core.check(b.manifest, b.text, "{{x}}", figs, log) == []
    log.write_text(json.dumps(dict(head, cik=1)) + "\n" + json.dumps(done) + "\n")
    assert core.check(b.manifest, b.text, "{{x}}", figs, log) == ["x: entry s1s1s1s1s1s1 is for CIK 1, not 47111"]
    log.write_text(json.dumps(done) + "\n")
    assert core.check(b.manifest, b.text, "{{x}}", figs, log) == ["x: entry s1s1s1s1s1s1 has no start line"]


def test_stray_digits_find_typed_figures_but_not_references():
    assert core.stray_digits("Section 5.03, not less than 2.0 to 1.0; 10-Q and 8-K; D-067, L101, K1; §17.4; "
                             "slice 10d and slice 10a-ii; {{x}}") == []  # fmt: skip
    assert core.stray_digits("a ratio of 12.25x and FY2027, at 2.0 times") == ["12.25x", "2.0", "FY2027,"]


def test_the_memo_template_types_every_figure():
    assert core.stray_digits(memo.TEMPLATE) == []  # no figure typed into the prose (ZZ2)
    keys = [f.key for f in memo.FIGS]
    assert len(keys) == len(set(keys)) == len(set(core.PLACEHOLDER.findall(memo.TEMPLATE)))
    assert set(keys) == set(core.PLACEHOLDER.findall(memo.TEMPLATE))
    assert {f.unit for f in memo.FIGS} <= set(core.UNITS)
    assert {f.command for f in memo.FIGS} == {memo.LTM, memo.LAD, memo.QTR, memo.COV, memo.REF, memo.HDR, memo.RSK}
    assert {f.scenario for f in memo.FIGS if f.command == memo.HDR} == {"base", "downside"}
    for words in ("DRAFT", "Draft for Guohuan's review", "Not a credit rating", "not investment advice",
                  "not approved by any committee or regulator",
                  "unvalidated", "D-006"):  # fmt: skip
        assert words in " ".join(memo.TEMPLATE.split())


def test_the_deliver_commands_build_and_check_a_draft(tmp_path, clean, monkeypatch, capsys):
    log, root = tmp_path / "log.jsonl", tmp_path / "out"
    evidence(log, "credit ltm", {"exit": 0, **RESULT})
    monkeypatch.setitem(cli.DELIVERABLES, "memo", ("credit_memo.md", types.SimpleNamespace(TEMPLATE=TEMPLATE,
                                                                                            FIGS=FIGS)))  # fmt: skip
    base = ["deliver", "memo", "--cik", "47111", "--as-of", "2026-11-28", "--log", str(log), "--out-root", str(root)]
    assert cli.main(base) == 0
    out = capsys.readouterr().out
    (folder,) = root.iterdir()
    assert f"Draft memo for CIK 47111 at 2026-11-28: {folder / 'credit_memo.md'}" in out and "6 figures" in out
    assert "--allow-dirty" not in out
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["kind"] == "memo" and manifest["file"] == "credit_memo.md" and manifest["allow_dirty"] is False
    assert body((folder / "credit_memo.md").read_text()).startswith("At 2026-09-27: 12.25x")
    assert cli.main(["deliver", "check", "--folder", str(folder)]) == 0
    assert "6 figures, 0 problems" in capsys.readouterr().out
    later = evidence(log, "credit ltm", {"exit": 0, **RESULT})  # a later run: a note, and the draft still checks
    assert cli.main(["deliver", "check", "--folder", str(folder)]) == 0
    out = capsys.readouterr().out
    assert f"6 figures, 0 problems\n  note: credit ltm at 2026-11-28: newer entry {later[:12]};" in out
    (folder / "credit_memo.md").write_text((folder / "credit_memo.md").read_text().replace("1.66x", "1.76x"))
    assert cli.main(["deliver", "check", "--folder", str(folder)]) == cli.EXIT_QA_FAILED
    assert "lev: 1.66x is not in the draft" in capsys.readouterr().out
    assert cli.main(["deliver", "check", "--folder", str(tmp_path)]) == cli.EXIT_NOT_FOUND
    text = body((folder / "credit_memo.md").read_text().replace("1.76x", "1.66x"))  # as an approved M3 draft
    (folder / "credit_memo.md").write_text(text)
    del manifest["stamp"]
    manifest["text_sha256"] = hashlib.sha256(text.encode()).hexdigest()
    (folder / "manifest.json").write_text(json.dumps(manifest))
    assert cli.main(["deliver", "check", "--folder", str(folder)]) == cli.EXIT_QA_FAILED
    assert "  - the draft has no stamp; only the three approved M3 drafts (D-122) may lack one\n" in (
        capsys.readouterr().out)  # fmt: skip
    monkeypatch.setattr(core, "UNSTAMPED", frozenset({core.manifest_sha256(manifest)}))
    assert cli.main(["deliver", "check", "--folder", str(folder)]) == 0
    assert "0 problems\n  note: no stamp: one of the three approved M3 drafts (D-122), pinned by its manifest hash\n" \
        in capsys.readouterr().out  # fmt: skip
    clean["state"] = "dirty"
    evidence(log, "credit ltm", {"exit": 0, **RESULT})
    assert cli.main([*base, "--allow-dirty"]) == 0 and "a trial, not a deliverable" in capsys.readouterr().out
    assert cli.main(["deliver", "memo", "--cik", "47111", "--as-of", "2026-11-29", "--log", str(log), "--out-root",
                     str(root)]) == cli.EXIT_NOT_FOUND  # fmt: skip
    assert "no memo: " in capsys.readouterr().err


def test_a_figure_can_read_a_result_at_its_own_cutoff(tmp_path, clean, monkeypatch):
    log = tmp_path / "log.jsonl"
    early = evidence(log, "value comps", {"exit": 0, "m": 2.46}, as_of=date(2026, 11, 27))
    evidence(log, "value comps", {"exit": 0, "m": 9.99})  # at the deliverable's own cutoff: not the one wanted
    figs = (Fig("m", "value comps", ("m",), "x", "LTM", as_of="2026-11-27"),)
    b = core.build("{{m}}", figs, log, 47111, "2026-11-28")
    assert body(b.text).startswith("2.5x\n") and f"| value comps | 2026-11-27 | {early[:12]} |" in b.text
    assert b.manifest["figures"][0]["as_of"] == "2026-11-27" and b.manifest["figures"][0]["entry_id"] == early
    assert core.check(b.manifest, b.text, "{{m}}", figs, log) == []
    moved = (Fig("m", "value comps", ("m",), "x", "LTM"),)  # the same figure, now at the deliverable's cutoff
    assert core.check(b.manifest, b.text, "{{m}}", moved, log) == [
        "m: its source, path, unit, period or scenario differs from the template",
        "the stamp's basis is ['as_of:2026-11-27'], not ['as_of:2026-11-28']",  # the template implies another stamp
        "the stamp's source_cutoffs is ['2026-11-27'], not ['2026-11-28']",
    ]
    old = json.loads(json.dumps(b.manifest))  # a 10b manifest has no per-figure cutoff (its own is meant), no stamp
    old["as_of"] = "2026-11-27"
    del old["stamp"]
    for u in old["figures"]:
        del u["as_of"]
    old["text_sha256"] = hashlib.sha256(body(b.text).encode()).hexdigest()
    monkeypatch.setattr(core, "UNSTAMPED", frozenset({core.manifest_sha256(old)}))
    assert core.check(old, body(b.text), "{{m}}", moved, log) == []
    with pytest.raises(ValueError, match="no usable run log entry for 'value comps' at 2026-11-26"):
        core.build("{{m}}", (Fig("m", "value comps", ("m",), "x", "LTM", as_of="2026-11-26"),), log, 47111,
                   "2026-11-28")  # fmt: skip


def test_the_valuation_template_types_every_figure():
    assert core.stray_digits(valuation.TEMPLATE) == []
    keys = [f.key for f in valuation.FIGS]
    assert len(keys) == len(set(keys)) and set(keys) == set(core.PLACEHOLDER.findall(valuation.TEMPLATE))
    assert {f.unit for f in valuation.FIGS} <= set(core.UNITS)
    assert {f.command for f in valuation.FIGS} == {valuation.WACC, valuation.DCF, valuation.BRIDGE, valuation.COMPS,
                                                   valuation.GRID_WG, valuation.GRID_MG, valuation.REV_RG,
                                                   valuation.REV_GM}  # fmt: skip
    assert {f.as_of for f in valuation.FIGS if f.command == valuation.COMPS} == {valuation.COMPS_AS_OF}
    assert {f.as_of for f in valuation.FIGS if f.command != valuation.COMPS} == {None}
    assert valuation.COMPS_AS_OF == "2026-11-27"  # the peers' closes are dated there (D-109, D-111)
    cells = {f.key: f.path for f in valuation.FIGS if f.path[:2] == ("grid", "cells")}
    assert len(cells) == 50  # row i, column j of each grid is cell [i][j] of its logged result
    assert all(path == ("grid", "cells", int(key[-2]), int(key[-1]), "value") for key, path in cells.items())
    assert "| {{wg_r1}} | {{wg_10}} | {{wg_11}} |" in valuation.TEMPLATE
    assert {
        "memo": ("credit_memo.md", memo),
        "valuation": ("valuation_report.md", valuation),
        "stress": ("stress_demo.md", stress),
        "exposure": ("exposure_note.md", exposure),
        "final-memo": ("final_credit_memo.md", final),
        "final-valuation": ("final_valuation_report.md", final),
        "case-study": ("case_study.md", case),
        "final-case-study": ("final_case_study.md", final),
        "presentation": ("presentation.md", presentation),
        "stress-report": ("stress_report.md", stress_report),
    } == cli.DELIVERABLES
    text = " ".join(valuation.TEMPLATE.split())
    for words in ("DRAFT", "Draft for Guohuan's review", "Not a recommendation", "not investment advice",
                  "not a price target", "never blended into the value", "H3", "L101", "L106",
                  "a cross-check"):  # fmt: skip
        assert words in text


def test_deliver_valuation_builds_its_own_file(tmp_path, clean, monkeypatch, capsys):
    log, root = tmp_path / "log.jsonl", tmp_path / "out"
    evidence(log, "credit ltm", {"exit": 0, **RESULT})
    monkeypatch.setitem(cli.DELIVERABLES, "valuation", ("valuation_report.md", types.SimpleNamespace(
        TEMPLATE=TEMPLATE, FIGS=FIGS)))  # fmt: skip
    assert cli.main(["deliver", "valuation", "--cik", "47111", "--as-of", "2026-11-28", "--log", str(log),
                     "--out-root", str(root)]) == 0  # fmt: skip
    (folder,) = root.iterdir()
    assert json.loads((folder / "manifest.json").read_text())["kind"] == "valuation"
    assert (folder / "valuation_report.md").exists() and not (folder / "credit_memo.md").exists()
    assert "Draft valuation for CIK 47111" in capsys.readouterr().out
    assert cli.main(["deliver", "check", "--folder", str(folder)]) == 0


def test_a_null_is_shown_only_in_the_words_its_figure_gives(tmp_path, clean):
    log = tmp_path / "log.jsonl"
    evidence(log, "liquidity headroom", {"exit": 0, "gap": None, "need": 12.0})
    figs = (Fig("gap", "liquidity headroom", ("gap",), "$m", "p", missing="none"),
            Fig("need", "liquidity headroom", ("need",), "$m", "p", missing="none"))  # fmt: skip
    b = core.build("{{gap}} / {{need}}", figs, log, 47111, "2026-11-28")
    assert body(b.text).startswith("none / 12.0\n") and b.manifest["figures"][0]["raw"] == "None"
    assert core.check(b.manifest, b.text, "{{gap}} / {{need}}", figs, log) == []
    with pytest.raises(ValueError, match="gap: None is not a number"):
        core.build("{{gap}}", (Fig("gap", "liquidity headroom", ("gap",), "$m", "p"),), log, 47111, "2026-11-28")


def test_the_stress_template_keeps_every_scenario_apart():
    assert core.stray_digits(stress.TEMPLATE) == []
    keys = [f.key for f in stress.FIGS]
    assert len(keys) == len(set(keys)) and set(keys) == set(core.PLACEHOLDER.findall(stress.TEMPLATE))
    assert {f.unit for f in stress.FIGS} <= set(core.UNITS) and {f.command for f in stress.FIGS} == {stress.HDR}
    for f in stress.FIGS[1:]:  # each figure reads its own scenario's column or change row
        sel = next(s for s in f.path if isinstance(s, dict))
        assert sel["scenario"] == f.scenario and f.key.startswith(stress.SHORT[f.scenario] + "_")
        if f.path[0] == "changes":
            assert f.scenario != "base" and f.unit.endswith(" change") and f.missing
            assert f.missing == ("by date" if sel["key"] == "first_gap" else "n.a.")
        if f.path[-1] == "value":
            assert f.missing == "none" and f.unit == ("x" if f.path[-2]["key"] in headroom.RATIOS else "$m")
    assert {f.scenario for f in stress.FIGS} == set(stress.SCENARIOS)
    assert [k for k, _, _ in stress.MEASURES] == [k for k, _ in headroom.ROWS]
    assert sum(f.path[0] == "changes" for f in stress.FIGS) == 5 * len(headroom.ROWS)
    assert "| Downside | {{d_validation}} | {{d_checks}} | {{d_run}} |" in stress.TEMPLATE
    assert "| Peak revolver draw, $m | {{d_peak_chg}} | {{rv_peak_chg}} |" in stress.TEMPLATE
    text = " ".join(stress.TEMPLATE.split())
    for words in ("DRAFT", "Draft for Guohuan's review", "not a forecast", "not a compliance conclusion",
                  "Unvalidated:", "Shortfall:", "says nothing about cash", "Only the base is validated"):  # fmt: skip
        assert words in text


def test_every_new_draft_opens_with_a_stamp_its_check_recomputes(tmp_path, clean):
    log = tmp_path / "log.jsonl"
    evidence(log, "credit ltm", {"exit": 0, **RESULT})  # recorded on 2026-12-14 (UTC)
    b = core.build(TEMPLATE, FIGS, log, 47111, "2026-11-28", built="2026-12-15")
    assert core.check(b.manifest, b.text, TEMPLATE, FIGS, log, today="2026-12-15") == []
    for field, value, problem in (
        ("basis", ["as_of:2026-11-27"], "the stamp's basis is ['as_of:2026-11-27'], not ['as_of:2026-11-28']"),
        ("as_of", "2026-11-27", "the stamp's as_of is '2026-11-27', not '2026-11-28'"),
        ("source_cutoffs", [], "the stamp's source_cutoffs is [], not ['2026-11-28']"),
        ("version", 2, "the stamp's version is 2, not 1"),
        ("built", "2026-12-13", "the stamp says built 2026-12-13, before the latest entry it rests on (2026-12-14)"),
        ("built", "2026-12-16", "the stamp says built 2026-12-16, after today (2026-12-15)"),
        ("built", "Dec 15", "the stamp's build date 'Dec 15' is not a date"),
    ):  # each field edited in the manifest and in the draft's stamp line, the text hash updated
        m = json.loads(json.dumps(b.manifest))
        m["stamp"][field] = value
        text = core.stamp_line(m["stamp"]) + b.text[b.text.index("\n\n") :]
        found = core.check(forged(m, text), text, TEMPLATE, FIGS, log, today="2026-12-15")
        assert found[0] == problem, (field, found)
    m = json.loads(json.dumps(b.manifest))
    del m["stamp"]["basis"]
    assert core.check(m, b.text, TEMPLATE, FIGS, log, today="2026-12-15") == [
        "the stamp's fields are not version, built, basis, as_of, source_cutoffs"
    ]
    m = json.loads(json.dumps(b.manifest))
    del m["stamp"]  # the stamp stripped from a new draft, its text and hash to match: caught (Codex AAH3)
    found = core.check(forged(m, body(b.text)), body(b.text), TEMPLATE, FIGS, log, today="2026-12-15")
    assert found == ["the draft has no stamp; only the three approved M3 drafts (D-122) may lack one"]
    text = b.text.replace("*Stamp v1: built 2026-12-15", "*Stamp v1: built 2026-12-14")  # the line alone edited
    assert core.check(forged(b.manifest, text), text, TEMPLATE, FIGS, log, today="2026-12-15")[0].startswith(
        "the draft is not its template rendered from the log: line 1, column 27"
    )


def test_the_filing_basis_comes_from_each_commands_source_policy(tmp_path, clean):
    assert core.basis_of("credit ltm", "2026-11-28") == "as_of:2026-11-28"
    assert core.basis_of("value comps", "2026-11-27") == "as_of:2026-11-27"
    assert core.basis_of("treasury leverage", "2026-11-28") == "own-year 10-K as filed"
    log = tmp_path / "log.jsonl"
    evidence(log, "monitor rules", {"exit": 0, "n": 3})
    with pytest.raises(ValueError, match="no filing basis is recorded for 'monitor rules' \\(D-180\\)"):
        core.build("{{n}}", (Fig("n", "monitor rules", ("n",), "count", "now"),), log, 47111, "2026-11-28")
    early = evidence(log, "value comps", {"exit": 0, "m": 2.46}, as_of=date(2026, 11, 27))
    evidence(log, "credit ltm", {"exit": 0, **RESULT})
    figs = (Fig("m", "value comps", ("m",), "x", "LTM", as_of="2026-11-27"), FIGS[0])
    b = core.build("{{m}} {{ratio}}", figs, log, 47111, "2026-11-28", built="2026-12-15")
    assert early[:12] in b.text and b.text.startswith(
        "*Stamp v1: built 2026-12-15 (UTC); filing basis as_of:2026-11-27, as_of:2026-11-28; as of 2026-11-28; "
        "source cutoffs 2026-11-27, 2026-11-28.*\n\n2.5x 12.25x\n"
    )


@needs_the_price_reports
def test_only_the_three_approved_m3_drafts_may_lack_a_stamp():
    found = set()
    for kind in ("credit_memo", "valuation_report", "stress_demo"):
        raw = Path(f"docs/deliverables/hsy/2026-11-28/{kind}/manifest.json").read_bytes()
        assert (
            "stamp" not in json.loads(raw) and core.manifest_sha256(json.loads(raw)) == hashlib.sha256(raw).hexdigest()
        )
        found.add(hashlib.sha256(raw).hexdigest())
    assert found == core.UNSTAMPED


def test_the_approved_exposure_note_is_the_stamped_draft_of_the_logged_hold_case():
    folder = Path("docs/deliverables/hsy/2026-11-28/exposure_note")  # approved by Guohuan (D-187)
    raw = (folder / "manifest.json").read_bytes()
    m = json.loads(raw)
    text = (folder / m["file"]).read_text()
    assert core.manifest_sha256(m) == hashlib.sha256(raw).hexdigest() not in core.UNSTAMPED
    assert (m["kind"], m["file"], m["cik"], m["as_of"], m["allow_dirty"]) == (
        "exposure", "exposure_note.md", 47111, "2026-11-28", False
    )  # fmt: skip
    assert m["code"] == {"commit": "d994de6e333a38177c42ee48ac20da7a5fd463d2", "dirty_paths": [], "state": "clean"}
    assert [(e["command"], e["entry_id"][:12]) for e in m["entries"]] == [("portfolio hold", "7e3e1f71d31b")]
    assert m["template_sha256"] == hashlib.sha256(exposure.TEMPLATE.encode()).hexdigest() and len(m["figures"]) == 21
    assert m["text_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert text.startswith(
        "*Stamp v1: built 2026-12-17 (UTC); filing basis simulated, no filing; as of 2026-11-28; source cutoffs "
        "2026-11-28.*\n\n# Simulated exposure note, The Hershey Company\n"
    )


def test_check_compares_each_figures_recorded_hash_code_and_digits(tmp_path, clean):
    """A manifest may not misstate a figure's result hash, code commit or digits, even when the shown text is right
    (Codex BAB2; D-219); an older manifest without the field is not refused for lacking it."""
    log = tmp_path / "log.jsonl"
    evidence(log, "credit ltm", {"exit": 0, **RESULT})
    b = core.build(TEMPLATE, FIGS, log, 47111, "2026-11-28")
    for name, wrong in (("result_sha256", "0" * 64), ("code", "b" * 40), ("digits", 3)):
        m = json.loads(json.dumps(b.manifest))
        key = m["figures"][0]["key"]
        m["figures"][0][name] = wrong
        assert any(p.startswith(f"{key}: the manifest's {name} {wrong!r} differs") for p in
                   core.check(m, b.text, TEMPLATE, FIGS, log)), name  # fmt: skip
    old = json.loads(json.dumps(b.manifest))
    for u in old["figures"]:
        for name in ("result_sha256", "code"):
            u.pop(name)
    assert not any("the manifest's" in p for p in core.check(old, b.text, TEMPLATE, FIGS, log))
