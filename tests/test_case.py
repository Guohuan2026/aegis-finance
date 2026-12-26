"""The case study at M4's depth (M5 slice 3a-i; D-194, D-195): universe-wide M4 entries quoted for one issuer, each
figure selecting that issuer's rows, the watchlist's release exit, the book's pinned watchlist and summed totals."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest

from aegis import runlog, runrecord
from aegis.deliver import case, committee, core
from aegis.deliver.core import PART, SUM, Fig

WHEN = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
NOV = date(2026, 11, 28)
ON, OFF = 1124198, 320193  # Fluor-like (on the watchlist, three facilities) and Apple-like (off it, one)
FYE = {ON: "2025-12-31", OFF: "2026-09-26"}
ACC = {ON: "0001124198-26-000007", OFF: "0000320193-26-000026"}
VALUES = {ON: {"ratio": "", "ebitda": "-310000000", "cover_base": "-9.0000", "cover_+300bp": "-9.0000",
               "usable_cash": "2194000000", "need_after_dividends": "", "revenue": "15503000000"},
          OFF: {"ratio": "0.1364", "ebitda": "171486000000", "cover_base": "", "cover_+300bp": "",
                "usable_cash": "56722000000", "need_after_dividends": "-108347000000",
                "revenue": "478834000000"}}  # fmt: skip
BOOK = {ON: [("term_loan", "178600000", "178600000", "0", "5-10y"), ("revolver", "321500000", "179500000",
                                                                      "142000000", "1-3y"),
             ("bond", "132300000", "132300000", "0", "3-5y")],
        OFF: [("revolver", "216300000", "85200000", "131100000", "5-10y")]}  # fmt: skip


@pytest.fixture
def clean(monkeypatch):
    monkeypatch.setattr(runrecord, "code_version", lambda: {"state": "clean", "commit": "a" * 40})


def _table() -> dict:
    rows = []
    for cik in (ON, OFF):
        for _, tool, figure, _unit in case.TREASURY:
            v = VALUES[cik][figure]
            rows.append({"cik": str(cik), "tool": tool, "figure": figure, "fiscal_year_end": FYE[cik],
                         "accession": ACC[cik], "value": v, "available": "yes" if v else "no",
                         "why": "" if v else "absent (the statement presents no line of this kind)"})  # fmt: skip
        rows.append({"cik": str(cik), "tool": "leverage", "figure": "ratio", "fiscal_year_end": "2023-12-31",
                     "accession": "older", "value": "9.9", "available": "yes", "why": ""})  # fmt: skip
    return {"exit": 0, "rows": rows}


def _watch(exit_code: int = 2, status: str = "release") -> dict:
    rows = []
    for cik, watch, why, name in ((ON, "on", "S2, S3 fired", "FLUOR CORP"), (OFF, "off", "", "APPLE INC")):
        for k in case.SIGNALS:
            state = "fired" if (cik == ON and k in ("S2", "S3")) else "cleared"
            rows.append({"cik": str(cik), "signal": k, "dimension": "funding", "state": state, "why": "",
                         "watch": watch, "watch_why": why, "name": name, "accession": ACC[cik],
                         "values": "15503000000; 16315000000" if k == "S7" else ""})  # fmt: skip
    return {"exit": exit_code, "count": {"status": status, "message": "fewer than twenty count"}, "rows": rows}


def _book(watch_id: str, watch_sha: str) -> dict:
    rows = [{"cik": cik, "facility": f, "commitment": c, "funded": fu, "undrawn": u, "maturity_bucket": b,
             "basis": "simulated, seed one, not a real position"}
            for cik in (ON, OFF) for f, c, fu, u, b in BOOK[cik]]  # fmt: skip
    return {"exit": 0, "config_sha256": "c" * 64, "g4_note": "G4 failed (D-164): a simulated book",
            "watchlist_entry": watch_id, "watchlist_result_sha256": watch_sha, "rows": rows}  # fmt: skip


def _log(tmp_path, watch: dict | None = None, pin_other: bool = False):
    log = tmp_path / "run_log.jsonl"
    runlog.evidence(case.TABLE, 47111, NOV, {}, {}, _table(), log=log, now=WHEN)
    wid = runlog.evidence(case.WATCH, 47111, NOV, {}, {}, watch or _watch(), log=log, now=WHEN)
    sha = runlog.result_of(wid, log)["result_sha256"]
    runlog.evidence(case.BOOK, 47111, NOV, {}, {}, _book("f" * 64 if pin_other else wid, sha), log=log, now=WHEN)
    return log


def test_a_case_study_quotes_only_its_issuers_rows_and_checks_exactly(tmp_path, clean):
    log = _log(tmp_path)
    on = case.build(log, ON, "2026-11-28", built="2026-12-17")
    off = case.build(log, OFF, "2026-11-28", built="2026-12-17")
    assert (on.manifest["fiscal_year_end"], on.manifest["facilities"]) == (FYE[ON], ["term_loan", "revolver", "bond"])
    assert (off.manifest["fiscal_year_end"], off.manifest["facilities"]) == (FYE[OFF], ["revolver"])
    assert case.check(on.manifest, on.text, log, "2026-12-17") == []
    assert case.check(off.manifest, off.text, log, "2026-12-17") == []
    assert "# Case study, FLUOR CORP" in on.text and "| Total | 632.4 | 490.4 | 142.0 | |" in on.text
    assert "| leverage | `ratio` | not available | no | absent" in on.text and "| S2 | funding | fired |" in on.text
    assert "| Total | 216.3 | 85.2 | 131.1 | |" in off.text and "watch flag is off" in off.text
    assert "16,315.0 $m" in on.text and "the gate reads release" in on.text
    assert on.manifest["stamp"]["basis"] == ["own-year 10-K as filed", "simulated, no filing"]
    assert all(f["path"][1]["cik"] == ON for f in on.manifest["figures"] if f["path"][0] == "rows" and
               isinstance(f["path"][1], dict) and SUM not in f["path"][1])  # fmt: skip


def test_the_template_types_no_figure_and_labels_every_statement(tmp_path, clean):
    for s in (case.Spec(ON, FYE[ON], ("term_loan", "revolver", "bond")), case.Spec(OFF, FYE[OFF], ("revolver",))):
        template, _ = case.template_and_figs(s)
        assert core.stray_digits(template) == []
        body = template.split("## Sources")[0]
        found = [p for n, x in enumerate(committee.statements(core.PLACEHOLDER.sub("v", body)), 1)
                 if not x.startswith("|") for p in committee.statement_problems(n, x)]  # fmt: skip
        assert found == []


def test_a_case_study_refuses_another_issuers_values(tmp_path, clean):
    log = _log(tmp_path)
    on = case.build(log, ON, "2026-11-28", built="2026-12-17")
    swapped = case.check(dict(on.manifest, cik=OFF), on.text, log, "2026-12-17")  # the other issuer's template
    assert "name: its source, path, unit, period or scenario differs from the template" in swapped
    assert "the manifest lists facilities ['term_loan', 'revolver', 'bond'], the book ['revolver']" in swapped
    text = on.text.replace("| Total | 632.4 | 490.4 | 142.0 | |", "| Total | 216.3 | 85.2 | 131.1 | |")
    assert any("the draft's text has changed" in p for p in case.check(on.manifest, text, log, "2026-12-17"))
    assert core.selects(Fig("x", case.BOOK, ("rows", {"facility": "bond"}, "funded"), "$m", "p"), ON) == (
        "x: a portfolio exposures figure must select its rows by CIK"
    )
    assert core.selects(Fig("x", case.BOOK, ("rows", {SUM: "funded", "where": {"cik": OFF}}), "$m", "p"), ON) == (
        "x: selects another issuer's rows, not CIK 1124198's"
    )
    assert core.selects(Fig("x", case.BOOK, ("totals", 0, "funded"), "$m", "p"), ON).endswith("by CIK")
    assert core.selects(Fig("x", case.BOOK, ("g4_note",), "text", "p"), ON) == ""
    assert core.selects(Fig("x", "credit ltm", ("ltm", "ratio"), "x", "p"), ON) == ""


@pytest.mark.parametrize(("exit_code", "status", "usable"), [(2, "release", True), (2, "met", False),
                                                              (1, "release", False), (0, "met", True)])  # fmt: skip
def test_only_the_watchlists_release_exit_is_quotable(tmp_path, clean, exit_code, status, usable):
    log = _log(tmp_path, watch=_watch(exit_code, status))
    assert (case.WATCH in core.sources(log, ON, "2026-11-28")) is usable


def test_the_case_study_needs_the_watchlist_its_book_pins(tmp_path, clean):
    log = _log(tmp_path, pin_other=True)
    with pytest.raises(ValueError, match="is not the one the book pins"):
        case.build(log, ON, "2026-11-28", built="2026-12-17")


def test_the_manifests_issuer_facts_are_rechecked(tmp_path, clean):
    log = _log(tmp_path)
    on = case.build(log, ON, "2026-11-28", built="2026-12-17")
    fewer = dict(on.manifest, facilities=["term_loan", "revolver"])
    assert any("the book ['term_loan', 'revolver', 'bond']" in p for p in case.check(fewer, on.text, log))
    older = dict(on.manifest, fiscal_year_end="2023-12-31")
    assert any("the latest filing's ['2025-12-31']" in p for p in case.check(older, on.text, log, "2026-12-17"))
    assert case.check({k: v for k, v in on.manifest.items() if k != "facilities"}, on.text, log)[0].startswith(
        "the manifest cannot fix"
    )


def test_a_universe_entry_serves_only_issuers_it_holds(tmp_path, clean):
    log = _log(tmp_path)
    assert set(core.sources(log, ON, "2026-11-28")) == {case.TABLE, case.WATCH, case.BOOK}
    assert core.sources(log, 789, "2026-11-28") == {}
    with pytest.raises(ValueError, match="no usable run log entry"):
        case.build(log, 789, "2026-11-28")


def test_walk_sums_splits_and_compares_ciks_as_numbers():
    rows = [{"cik": "7", "v": "1.5"}, {"cik": 7, "v": "2"}, {"cik": "8", "v": "9"}]
    assert core.walk({"r": rows}, ("r", {SUM: "v", "where": {"cik": 7}})) == "3.5"
    assert core.walk({"r": rows}, ("r", {"cik": 8}, "v")) == "9"
    assert core.walk({"s": "10; 20"}, ("s", {PART: 1})) == "20"
    with pytest.raises(ValueError, match="matches no items"):
        core.walk({"r": rows}, ("r", {SUM: "v", "where": {"cik": 9}}))
    with pytest.raises(ValueError, match="no part 2"):
        core.walk({"s": "10; 20"}, ("s", {PART: 2}))
    assert core.show("", "x", missing="not available") == "not available"
    with pytest.raises(ValueError):
        core.show("", "x")


def test_the_cli_builds_and_checks_a_case_study(tmp_path, clean, capsys):
    from aegis import cli

    log = _log(tmp_path)
    out = tmp_path / "out"
    assert cli.main(["deliver", "case-study", "--cik", str(ON), "--as-of", "2026-11-28", "--log", str(log),
                     "--out-root", str(out)]) == 0  # fmt: skip
    (folder,) = out.iterdir()
    assert json.loads((folder / "manifest.json").read_text())["kind"] == "case-study"
    assert cli.main(["deliver", "check", "--folder", str(folder), "--log", str(log)]) == 0
    assert "0 problems" in capsys.readouterr().out


def test_the_check_refuses_a_figure_that_picks_another_issuers_rows(tmp_path, clean):
    log = _log(tmp_path)
    template, figs = case.template_and_figs(case.Spec(OFF, FYE[OFF], ("revolver",)))
    off = core.build(template, figs, log, OFF, "2026-11-28", built="2026-12-17")
    relabelled = dict(off.manifest, cik=ON)  # Apple's rows passed off as Fluor's: every row figure is refused
    problems = core.check(relabelled, off.text, template, figs, log, "2026-12-17")
    assert "name: selects another issuer's rows, not CIK 1124198's" in problems
    assert not any(p.startswith(("gate_status:", "config:", "g4:")) for p in problems)  # universe-wide fields
    with pytest.raises(ValueError, match="selects another issuer's rows"):
        core.build(template, figs, log, ON, "2026-11-28", built="2026-12-17")


def test_fluors_approved_case_study_is_pinned():
    """Fluor's case study, approved by Guohuan (D-197): built from clean commit 0bcafaa on the three M4 entries, its
    issuer facts and text the ones its manifest hashes; `aegis deliver check` repeats it against the local run log."""
    import hashlib
    from pathlib import Path

    base = Path("docs/deliverables/flr/2026-11-28/case_study")
    raw = (base / "manifest.json").read_bytes()
    m = json.loads(raw)
    text = (base / m["file"]).read_text()
    assert hashlib.sha256(raw).hexdigest() == "922667d041b170313d858d986d818bd465d3de65765c775d4c61159751ef3506"
    want = (case.KIND, case.FILE, ON, "2026-11-28", False)
    assert (m["kind"], m["file"], m["cik"], m["as_of"], m["allow_dirty"]) == want
    assert m["code"] == {"commit": "0bcafaa64af0949e410b4c8d67eebf829dcae7e6", "dirty_paths": [], "state": "clean"}
    assert (m["fiscal_year_end"], m["facilities"]) == (FYE[ON], ["term_loan", "revolver", "bond"])
    assert sorted(e["entry_id"][:12] for e in m["entries"]) == ["367792fa4043", "3f534829f9ef", "af6e1196fb30"]
    assert m["text_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert text.startswith("*Stamp v1: built 2026-12-17 (UTC);") and "# Case study, FLUOR CORP" in text
    assert "## What this case cannot say" in text and ".." not in text.replace("...", "")


def test_apples_approved_case_study_is_pinned():
    """Apple's case study, approved by Guohuan (D-200): built from clean commit 1d894b0 on the three M4 entries, its
    issuer facts and text the ones its manifest hashes; `aegis deliver check` repeats it against the local run log."""
    import hashlib
    from pathlib import Path

    base = Path("docs/deliverables/aapl/2026-11-28/case_study")
    raw = (base / "manifest.json").read_bytes()
    m = json.loads(raw)
    text = (base / m["file"]).read_text()
    assert hashlib.sha256(raw).hexdigest() == "c53a7564b5b549727b7ad42c9779794e0c7c430f16005956782cea4871bb4e95"
    want = (case.KIND, case.FILE, OFF, "2026-11-28", False)
    assert (m["kind"], m["file"], m["cik"], m["as_of"], m["allow_dirty"]) == want
    assert m["code"] == {"commit": "1d894b0187e87405aa2c921569182ea835fd29af", "dirty_paths": [], "state": "clean"}
    assert (m["fiscal_year_end"], m["facilities"]) == (FYE[OFF], ["revolver"])
    assert sorted(e["entry_id"][:12] for e in m["entries"]) == ["367792fa4043", "3f534829f9ef", "af6e1196fb30"]
    assert m["text_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert text.startswith("*Stamp v1: built 2026-12-17 (UTC);") and "# Case study, APPLE INC" in text
    assert "## What this case cannot say" in text and ".." not in text.replace("...", "")
