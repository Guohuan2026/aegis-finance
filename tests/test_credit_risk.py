"""The qualitative risk template (M3 increment 4, slice 4e; D-088)."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import pytest

from aegis import cli, runlog
from aegis.credit import risk

ROOT = Path(__file__).resolve().parents[1]
NOV = date(2026, 11, 28)


def rows(path: Path) -> list[dict[str, str]]:
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def write(path: Path, fields, data) -> Path:
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(data)
    return path


def test_the_curated_assessment_scores_every_factor_once():
    rubric = risk.read_rubric(ROOT / risk.RUBRIC)
    a = risk.assessment(47111, NOV, rubric, risk.read_scores(ROOT / risk.SCORES))
    assert [f.factor_id for f, _ in a.rows] == [f.factor_id for f in rubric]
    assert {f.family for f in rubric} == set(risk.FAMILIES)
    by_id = {f.factor_id: s.score for f, s in a.rows}
    assert by_id == {"B1": 4, "B2": 2, "B3": 2, "F1": 2, "F2": 2, "F3": 3, "F4": 1, "F5": 1, "F6": 3, "F7": 2}
    assert a.mean("business") == pytest.approx(8 / 3) and a.mean("financial") == pytest.approx(2.0)
    assert all(s.scored_by == "Claude, under Guohuan's standing instruction" for _, s in a.rows)


def test_an_assessment_dated_after_the_cutoff_is_never_read(tmp_path):
    data = rows(ROOT / risk.SCORES)
    later = [{**r, "as_of": "2027-02-20", "score": "5"} for r in data]
    path = write(tmp_path / "s.csv", risk.SCORE_FIELDS, data + later)
    rubric = risk.read_rubric(ROOT / risk.RUBRIC)
    scores = risk.read_scores(path)
    assert risk.assessment(47111, NOV, rubric, scores).as_of == NOV  # the later one is not visible yet
    after = risk.assessment(47111, date(2027, 2, 20), rubric, scores)
    assert after.as_of == date(2027, 2, 20) and after.mean("financial") == 5.0
    with pytest.raises(ValueError, match="dated on or before 2026-11-27"):
        risk.assessment(47111, date(2026, 11, 27), rubric, scores)
    with pytest.raises(ValueError, match="no risk assessment for CIK 1"):
        risk.assessment(1, NOV, rubric, scores)


@pytest.mark.parametrize(("change", "message"), [
    (lambda d: d[:-1], "missing \\['F7'\\]"),
    (lambda d: [*d, d[0]], "scores B1 twice"),
    (lambda d: [*d, {**d[0], "factor_id": "X9"}], "unknown \\['X9'\\]"),
])  # fmt: skip
def test_an_incomplete_assessment_is_refused(tmp_path, change, message):
    path = write(tmp_path / "s.csv", risk.SCORE_FIELDS, change(rows(ROOT / risk.SCORES)))
    with pytest.raises(ValueError, match=message):
        risk.assessment(47111, NOV, risk.read_rubric(ROOT / risk.RUBRIC), risk.read_scores(path))


@pytest.mark.parametrize(("field", "value", "message"), [
    ("score", "0", "whole number 1-5"),
    ("score", "6", "whole number 1-5"),
    ("score", "2.5", "whole number 1-5"),
    ("score", "", "whole number 1-5"),
    ("reason", "", "needs a reason"),
    ("evidence", "", "needs a reason"),
    ("scored_by", "", "needs a reason"),
    ("scored_in", "", "needs a reason"),
])  # fmt: skip
def test_a_bad_score_row_is_refused(tmp_path, field, value, message):
    data = rows(ROOT / risk.SCORES)
    data[3][field] = value
    with pytest.raises(ValueError, match=message):
        risk.read_scores(write(tmp_path / "s.csv", risk.SCORE_FIELDS, data))


@pytest.mark.parametrize(("field", "value"), [
    ("factor_id", ""), ("factor_id", "B1"), ("family", "market"), ("factor", ""), ("score_3", ""),
])  # fmt: skip
def test_a_bad_rubric_row_is_refused(tmp_path, field, value):
    data = rows(ROOT / risk.RUBRIC)
    data[2][field] = value
    with pytest.raises(ValueError, match="needs a unique id"):
        risk.read_rubric(write(tmp_path / "r.csv", risk.RUBRIC_FIELDS, data))


def test_wrong_columns_are_refused(tmp_path):
    data = [{k: v for k, v in r.items() if k != "evidence"} for r in rows(ROOT / risk.SCORES)]
    with pytest.raises(ValueError, match="columns must be"):
        risk.read_scores(write(tmp_path / "s.csv", [f for f in risk.SCORE_FIELDS if f != "evidence"], data))
    data = rows(ROOT / risk.RUBRIC)
    with pytest.raises(ValueError, match="columns must be"):
        risk.read_rubric(
            write(tmp_path / "r.csv", [*risk.RUBRIC_FIELDS, "weight"], [{**r, "weight": "1"} for r in data])
        )


def test_the_cli_prints_the_label_scores_reasons_and_means(capsys, tmp_path):
    base = [
        "credit",
        "risk",
        "--cik",
        "47111",
        "--rubric",
        str(ROOT / risk.RUBRIC),
        "--scores",
        str(ROOT / risk.SCORES),
    ]
    assert cli.main([*base, "--as-of", "2026-11-28"]) == 0
    out = capsys.readouterr().out
    assert "the assessment dated 2026-11-28 (qualitative judgment, not a credit rating" in out
    assert "Business risk (unweighted mean 2.7)" in out and "Financial risk (unweighted mean 2.0)" in out
    assert "  B1 commodity input costs: 4\n      reason: " in out and out.count("      evidence: ") == 10
    assert "not a credit rating and not a forecast" in out
    assert cli.main([*base, "--as-of", "2026-11-27"]) == cli.EXIT_NOT_FOUND
    assert "no risk assessment: " in capsys.readouterr().err
    bad = write(tmp_path / "s.csv", risk.SCORE_FIELDS, rows(ROOT / risk.SCORES)[:-1])
    assert cli.main([*base[:-1], str(bad), "--as-of", "2026-11-28"]) == cli.EXIT_NOT_FOUND


@pytest.mark.parametrize("name", ["risk_scores.csv", "risk_rubric.csv"])
def test_a_row_with_an_unquoted_comma_is_refused(tmp_path, name):
    lines = (ROOT / "data" / "curated" / name).read_text().splitlines()
    path = tmp_path / name
    path.write_text("\n".join([*lines, lines[1] + ",extra", lines[2].rsplit(",", 1)[0]][: len(lines) + 1]) + "\n")
    read = risk.read_scores if name == "risk_scores.csv" else risk.read_rubric
    with pytest.raises(ValueError, match="wrong number of fields"):
        read(path)
    path.write_text("\n".join([*lines, lines[2].rsplit(",", 1)[0]]) + "\n")  # one field short
    with pytest.raises(ValueError, match="wrong number of fields"):
        read(path)


def test_with_a_log_the_command_writes_one_evidence_line(capsys, tmp_path):
    base = ["credit", "risk", "--cik", "47111", "--rubric", str(ROOT / risk.RUBRIC), "--scores",
            str(ROOT / risk.SCORES), "--as-of", "2026-11-28"]  # fmt: skip
    log = tmp_path / "log.jsonl"
    assert cli.main(base) == 0 and "evidence: run log entry" not in capsys.readouterr().out  # no --log, no line (D-118)
    assert not log.exists()
    assert cli.main([*base, "--log", str(log)]) == 0
    (e,) = runlog.read_log(log)
    assert f"evidence: run log entry {e['entry_id'][:12]} in {log}" in capsys.readouterr().out
    assert (e["event"], e["command"], e["cik"], e["as_of"]) == ("evidence", "credit risk", 47111, "2026-11-28")
    assert sorted(e["inputs"]) == ["rubric", "scores"] and e["config"]["runs"] == []
    assert e["result"]["exit"] == 0 and e["result"]["assessment"]["as_of"] == "2026-11-28"
    assert runlog.result_of(e["entry_id"], log) == e
    assert cli.main([*base[:-1], "2026-11-27", "--log", str(log)]) == cli.EXIT_NOT_FOUND  # nothing to record
    assert len(runlog.read_log(log)) == 1


def test_an_evidence_line_records_settings_and_refuses_what_it_cannot_record(tmp_path, capsys):
    import argparse

    f = tmp_path / "in.csv"
    f.write_text("x\n")
    ns = argparse.Namespace(cik=47111, as_of=date(2026, 11, 28), table=f, out=tmp_path / "none", years=3,
                            instruments=str(f), func=print, log=tmp_path / "log.jsonl")  # fmt: skip
    assert cli._evidence(ns, "credit x", 1, {"v": 2}) == 1
    (e,) = runlog.read_log(ns.log)
    assert sorted(e["inputs"]) == ["instruments", "table"]  # a text path to a file is hashed too
    assert e["config"] == {"as_of": "2026-11-28", "cik": 47111, "out": str(tmp_path / "none"), "years": 3, "runs": []}
    assert e["result"] == {"exit": 1, "v": 2}
    assert cli._evidence(ns, "credit x", 0, {"v": float("nan")}) == cli.EXIT_QA_FAILED
    assert "no evidence line: " in capsys.readouterr().err and len(runlog.read_log(ns.log)) == 1
    ns.log = None
    assert cli._evidence(ns, "credit x", 0, {"v": float("nan")}) == 0  # without --log nothing is recorded


@pytest.mark.parametrize("words", [("credit", "metrics"), ("credit", "bridge"), ("credit", "cfads"),
    ("credit", "ladder"), ("credit", "ltm"), ("credit", "risk"), ("liquidity", "quarterly"), ("liquidity", "covenant"),
    ("liquidity", "headroom"), ("liquidity", "refinancing"), ("value", "wacc"), ("value", "comps")])  # fmt: skip
def test_every_cited_command_takes_a_log(words, capsys):
    with pytest.raises(SystemExit):
        cli.main([*words, "--help"])
    assert "--log LOG" in capsys.readouterr().out
