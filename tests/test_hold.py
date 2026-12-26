"""The standalone hold case and its note (M5 slice 2a-ii; D-181, D-183, Codex AAK): Hershey's simulated exposure from
the pinned generator, logged apart from the M4 book, and the stamped note the committee quotes. SIMULATED amounts."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from aegis import cli, runlog, runrecord
from aegis.deliver import committee, core, exposure
from aegis.deliver.core import Fig
from aegis.portfolio import exposures as x

CUT = "2026-11-28"
NOT_HELD = {"held": False, "commitment": None, "funded": None, "undrawn": None, "maturity_bucket": None}
TABLE = (
    "| Term loan | no | none | none | none | none |\n| Revolver | no | none | none | none | none |\n"
    "| Bond holding | yes | 15.7 | 15.7 | 0.0 | 1-3y |\n| Total | | 15.7 | 15.7 | 0.0 | |"
)


@pytest.fixture(scope="module")
def config():
    return x.read_config()


@pytest.fixture
def held(tmp_path, monkeypatch, config):
    """A run log holding Hershey's hold case, logged from clean code."""
    monkeypatch.setattr(runrecord, "code_version", lambda: {"state": "clean", "commit": "a" * 40})
    log = tmp_path / "log.jsonl"
    result = {"exit": 0, **x.hold(config, 47111)}
    runlog.evidence("portfolio hold", 47111, date(2026, 11, 28), {}, {}, result, log=log,
                    now=datetime(2026, 12, 17, 9, 0, tzinfo=UTC))  # fmt: skip
    return log


def test_hershey_holds_one_simulated_bond_and_every_facility_type_is_listed(config):
    case = x.hold(config, 47111)
    assert case["facilities"] == [
        {"facility": "term_loan", **NOT_HELD},
        {"facility": "revolver", **NOT_HELD},
        {"facility": "bond", "held": True, "commitment": "15700000", "funded": "15700000", "undrawn": "0",
         "maturity_bucket": "1-3y"},
    ]  # fmt: skip
    assert case["totals"] == {"commitment": "15700000", "funded": "15700000", "undrawn": "0"}
    assert case["simulated"] is True and case["config_sha256"] == x.APPROVED_CONFIG_SHA256
    assert (case["basis"], case["g4_note"], case["currency"]) == (config.basis, x.G4_NOTE, "USD")


def test_the_hold_case_agrees_with_the_book_and_keeps_funded_and_undrawn_apart(config):
    for cik in (1, 2, 47111):  # 1 and 2 hold all three facilities, each with a part-drawn revolver
        case, mine = x.hold(config, cik), {e.facility: e for e in x.book(config, cik)}
        assert [f["facility"] for f in case["facilities"]] == list(x.FACILITIES)
        assert [f["facility"] for f in case["facilities"] if f["held"]] == list(mine)
        for f in (f for f in case["facilities"] if f["held"]):
            e = mine[f["facility"]]
            got = (Decimal(f["commitment"]), Decimal(f["funded"]), Decimal(f["undrawn"]), f["maturity_bucket"])
            assert got == (e.commitment, e.funded, e.undrawn, e.maturity_bucket)
            assert got[1] + got[2] == got[0]
        for k in ("commitment", "funded", "undrawn"):
            assert Decimal(case["totals"][k]) == sum((getattr(e, k) for e in mine.values()), Decimal(0))
    assert x.hold(config, 1)["totals"] == {"commitment": "340000000", "funded": "218200000", "undrawn": "121800000"}


def test_the_hold_command_logs_one_line_apart_from_the_m4_book(tmp_path, monkeypatch, capsys, config):
    monkeypatch.setattr(runrecord, "code_version", lambda: {"state": "clean", "commit": "a" * 40})
    log = tmp_path / "log.jsonl"
    assert cli.main(["portfolio", "hold", "--cik", "47111", "--as-of", CUT, "--log", str(log)]) == 0
    out = capsys.readouterr().out
    assert out.startswith(x.BANNER + "\nCIK 47111: a standalone hold case dated 2026-11-28, outside the M4 book; ")
    assert "\nbond         yes           15.7       15.7         0.0  1-3y\n" in out
    (line,) = runlog.read_log(log)
    assert (line["command"], line["cik"], line["as_of"]) == ("portfolio hold", 47111, CUT)
    assert line["result"] == {"exit": 0, **x.hold(config, 47111)}
    assert line["inputs"]["config"]["sha256"] == x.APPROVED_CONFIG_SHA256
    assert cli.main(["portfolio", "hold", "--cik", "1", "--as-of", CUT]) == 0  # no --log: nothing written
    assert "\nrevolver     yes          255.8      134.0       121.8  0-1y\n" in capsys.readouterr().out
    edited = tmp_path / "exposures.toml"
    edited.write_text(Path("configs/exposures.toml").read_text().replace("seed = 20261216", "seed = 20261217"))
    argv = ["portfolio", "hold", "--cik", "47111", "--as-of", CUT, "--config", str(edited), "--log", str(log)]
    assert cli.main(argv) == cli.EXIT_NOT_FOUND
    assert "is not the approved one (45561f89a954); a change needs a new decision" in capsys.readouterr().err
    assert len(runlog.read_log(log)) == 1


def test_the_note_is_stamped_simulated_and_checks_exactly(held):
    built = core.build(exposure.TEMPLATE, exposure.FIGS, held, 47111, CUT, built="2026-12-17")
    assert built.text.startswith(
        "*Stamp v1: built 2026-12-17 (UTC); filing basis simulated, no filing; as of 2026-11-28; source cutoffs "
        "2026-11-28.*\n\n# Simulated exposure note, The Hershey Company\n"
    )
    assert TABLE in built.text
    assert (
        "configuration with\nSHA-256 45561f89a954b502ec3e5c68e7d7ab7519f263666be4d1d2548d55779cda8f28 (D-165)"
        in built.text
    )
    assert core.check(built.manifest, built.text, exposure.TEMPLATE, exposure.FIGS, held) == []
    swapped = built.text.replace(
        "| Bond holding | yes | 15.7 | 15.7 | 0.0 |", "| Bond holding | yes | 15.7 | 0.0 | 15.7 |"
    )
    assert core.check(built.manifest, swapped, exposure.TEMPLATE, exposure.FIGS, held) != []


def test_the_note_cannot_quote_the_m4_book(tmp_path, monkeypatch):
    monkeypatch.setattr(runrecord, "code_version", lambda: {"state": "clean", "commit": "a" * 40})
    log = tmp_path / "log.jsonl"
    result = {"exit": 0, "totals": [{"funded": "1"}], "rows": [{"cik": 1124198, "facility": "bond", "funded": "1"}]}
    runlog.evidence("portfolio exposures", 47111, date(2026, 11, 28), {}, {}, result, log=log)
    with pytest.raises(ValueError, match="no usable run log entry for 'portfolio hold' at 2026-11-28"):
        core.build(exposure.TEMPLATE, exposure.FIGS, log, 47111, CUT, built="2026-12-17")
    book = (Fig("funded", "portfolio exposures", ("totals", 0, "funded"), "$m from $", "the M4 book"),)
    with pytest.raises(ValueError, match="funded: a portfolio exposures figure must select its rows by CIK"):
        core.build("Funded {{funded}} $m.\n", book, log, 47111, CUT, built="2026-12-17")  # totals by watch state
    own = (Fig("funded", "portfolio exposures", ("rows", {"cik": 47111}, "funded"), "$m from $", "the M4 book"),)
    with pytest.raises(ValueError, match="no usable run log entry for 'portfolio exposures'"):
        core.build("Funded {{funded}} $m.\n", own, log, 47111, CUT, built="2026-12-17")  # Hershey is not in it
    assert core.basis_of("portfolio hold", CUT) == "simulated, no filing"
    assert core.basis_of("portfolio exposures", CUT) == "simulated, no filing"  # the case studies' book (D-195)


def test_every_statement_of_the_note_carries_its_label_and_the_exposure_is_an_assumption():
    body = [s for s in committee.statements(exposure.TEMPLATE) if not s.startswith("|")]
    assert len(body) == 5 and body[0].startswith("**Assumption.** SIMULATED:")
    assert [p for n, s in enumerate(body, 1) for p in committee.statement_problems(n, s)] == []


def test_the_exposure_kind_builds_and_checks_through_the_command_line(held, tmp_path, capsys):
    out_root = tmp_path / "out"
    argv = ["deliver", "exposure", "--cik", "47111", "--as-of", CUT, "--log", str(held), "--out-root", str(out_root)]
    assert cli.main(argv) == 0
    (folder,) = out_root.iterdir()
    manifest = json.loads((folder / "manifest.json").read_text())
    assert (manifest["kind"], manifest["file"], manifest["stamp"]["basis"]) == (
        "exposure",
        "exposure_note.md",
        ["simulated, no filing"],
    )
    capsys.readouterr()
    assert cli.main(["deliver", "check", "--folder", str(folder)]) == 0
    assert capsys.readouterr().out == f"Check of {folder / 'exposure_note.md'}: 21 figures, 0 problems\n"
