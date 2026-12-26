"""Design v2's safeguards (D-221, BAD7; Amendment 1, D-224), on synthetic data only."""

from __future__ import annotations

import csv
import fcntl
import hashlib
import json
import subprocess
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from aegis import cli, runlog, runrecord
from aegis.monitor import engine as me
from aegis.universe import admit, filings, groups, rank, recount
from tests.test_monitor_watchlist import world as monitor_world


def listed(n: int = 170) -> list[dict[str, str]]:
    return [{"position": str(p), "tier": rank._tier(p), "cik": str(5000 + p), "name": f"Co {p}",
             "sic_group": f"{'ABCDEFI'[p % 7]} group"} for p in range(1, n + 1)]  # fmt: skip


def at(position: int, cik: int) -> rank.Ranked:
    return rank.Ranked(position, rank._tier(position), rank.Candidate(cik, f"Co {cik}", group="E"))


def test_the_v2_list_must_fill_its_design_exactly():
    admit.require_design(listed(), "v2")
    admit.require_design(listed(70), "v1")
    with pytest.raises(ValueError, match="needs 170 places; the list has 169"):
        admit.require_design(listed(169), "v2")
    wrong = listed()
    wrong[70]["tier"] = "reserve 4"
    with pytest.raises(ValueError, match="tier is not the rule's: 71"):
        admit.require_design(wrong, "v2")
    twice = listed()
    twice[169]["cik"] = twice[0]["cik"]
    with pytest.raises(ValueError, match="listed twice"):
        admit.require_design(twice, "v2")


def test_a_result_needs_exactly_the_listed_issuers():
    places = listed()
    judged = [admit.Judged(p, None) for p in places]
    admit.require_all_judged(admit.Outcome(judged, [], "spent", ""), places)
    for part in (judged[:-1], [*judged, judged[0]], [*judged[:-1], judged[0]]):
        with pytest.raises(ValueError, match="not exactly the 170"):
            admit.require_all_judged(admit.Outcome(part, [], "met", ""), places)


def test_one_business_counts_once_through_unlisted_parents():
    eligible = [at(101, 3), at(94, 2), at(66, 9), at(5, 7)]
    ciks = lambda pairs: [r.candidate.cik for r in groups.one_per_business(eligible, pairs)]  # noqa: E731
    assert ciks([]) == [7, 9, 2, 3]
    assert ciks([(3, 2)]) == [7, 9, 2]  # the higher-ranked stays, parent or not
    assert ciks([(50, 2), (50, 3)]) == [7, 9, 2]  # 50 is not listed
    assert ciks([(50, 2), (60, 50), (60, 9)]) == [7, 9, 3]
    assert ciks([(60, 9), (50, 3), (60, 50), (50, 2)]) == [7, 9]
    assert ciks([(60, 50), (70, 50), (60, 2), (70, 3)]) == [7, 9, 2]  # joined through a shared subsidiary
    assert [r.candidate.cik for r in groups.one_per_business(eligible[:1], [(3, 2)])] == [3]  # the other not eligible


def test_the_register_needs_evidence_for_every_pair(tmp_path: Path):
    good = ["1581990", "Parent", "1070423", "Sub", "0001581990-26-000012", "consolidates it, Note 1"]

    def write(*rows: list[str], header=groups.FIELDS) -> Path:
        with open(tmp_path / "g.csv", "w", newline="") as fh:
            csv.writer(fh, lineterminator="\n").writerows([header, *rows])
        return tmp_path / "g.csv"

    assert groups.read(write(good)) == [(1581990, 1070423)]
    assert groups.read(write()) == []
    for i, value, message in ((5, "", "every field"), (4, "26-12", "10-K accession"), (0, "x", "two different CIKs"),
                              (0, "1070423", "two different CIKs")):  # fmt: skip
        with pytest.raises(ValueError, match=message):
            groups.read(write([*good[:i], value, *good[i + 1 :]]))
    with pytest.raises(ValueError, match="appears twice"):
        groups.read(write(good, good))
    with pytest.raises(ValueError, match="header must be"):
        groups.read(write(good, header=["a"]))


# the judging


def faked(monkeypatch, status=lambda position: "pass", missing=(), zipped=None):
    """Every place has zips except `missing`; judge_one gives `status(position)` without reading a filing."""

    def judge_one(place, zips, cache, manifest, defects):
        kind = status(int(place["position"]))
        blocking = [admit.TAXONOMY_MISSING] if kind == "taxonomy" else ["x"]
        status_ = "refused" if kind in ("taxonomy", "refused") else "pass"
        year = SimpleNamespace(status=status_, conflicts=[], blocking=blocking, zip=zipped)
        return Faked(place, SimpleNamespace(status="fail" if kind in ("taxonomy", "refused") else kind,
                                            years=[year], conflicts=[]))  # fmt: skip

    monkeypatch.setattr(admit, "zips_of", lambda place, raw: None if int(place["position"]) in missing else [])
    monkeypatch.setattr(admit, "judge_one", judge_one)


class Faked(admit.Judged):
    """A judged issuer whose conflict set is just its CIK."""

    @property
    def conflict_set(self) -> list:
        return []

    @property
    def conflict_set_sha256(self) -> str:
        return hashlib.sha256(self.place["cik"].encode()).hexdigest()


def run(**kw) -> admit.Outcome:
    return admit.judge(kw.pop("ranked", listed()), Path("raw"), Path("cache"), Path("m.json"), design="v2", **kw)


def test_v2_judges_all_170_even_when_the_first_30_already_meet_the_count(monkeypatch):
    faked(monkeypatch)
    met = run()
    assert met.status == "met" and met.design == "v2" and len(met.judged) == 170
    assert "the logged monitor recount decides" in met.message and "is met" not in met.message
    v1 = admit.judge(listed(70), Path("raw"), Path("cache"), Path("m.json"))
    assert v1.status == "met" and v1.design == "v1" and len(v1.judged) == 30


def test_v2_ends_when_all_170_fall_short(monkeypatch):
    faked(monkeypatch, lambda p: "pass" if p <= 19 else "fail")
    short = run()
    assert short.status == "spent" and len(short.judged) == 170 and short.counted == []
    assert "G4 stays failed under amended design v2, and the search ends" in short.message
    assert "release" not in short.message


def test_v2_stops_for_a_download_and_refuses_an_early_tier(monkeypatch):
    faked(monkeypatch, missing={150})
    held = run()
    assert (held.status, held.tier, len(held.judged)) == ("download", "extension 1", 70)
    assert "xbrl-plan --tier extension-1" in held.message and "release" not in held.message
    with pytest.raises(ValueError, match="always judges every tier"):
        run(through="reserve 4")
    with pytest.raises(ValueError, match="needs 170 places; the list has 70"):
        run(ranked=listed(70))


def test_a_held_issuer_is_undecided_until_cleared_or_rejected_with_evidence(monkeypatch, tmp_path):
    held_at = (71, 72, 73, 74, 75)
    faked(monkeypatch, lambda p: "review" if p in held_at else "pass")
    outcome = run()
    held = [j for j in outcome.judged if j.issuer.status == "review"]
    held[0].clearance = {"decision": "D-1"}
    package = tmp_path / "package.md"
    package.write_text(" ".join(j.conflict_set_sha256 for j in held[:-1]))

    def row(j, status):
        return {"cik": j.place["cik"], "status": status, "conflict_set_sha256": j.conflict_set_sha256,
                "conflicts": "0", "package": str(package)}  # fmt: skip

    other = row(held[3], "rejected") | {"conflict_set_sha256": "0" * 64}  # an earlier conflict set
    reviews = [row(held[1], "rejected"), row(held[2], "approved"), other, row(held[4], "rejected")]
    # the last one's package does not name its conflict set, so nothing shows it was looked at (Codex BAF3)
    assert admit.undecided(outcome, reviews) == [held[k].place["cik"] for k in (2, 3, 4)]
    assert admit.undecided(outcome, []) == [j.place["cik"] for j in held[1:]]


def test_committed_means_the_same_bytes_as_the_current_commit(tmp_path):
    def git(*a):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True
        )

    git("init", "-q")
    (tmp_path / "a.json").write_text("one\n")
    git("add", "a.json")
    git("commit", "-qm", "a")
    (tmp_path / "b.json").write_text("one\n")
    assert runrecord.committed(tmp_path / "a.json", tmp_path)
    assert not runrecord.committed(tmp_path / "b.json", tmp_path)  # never committed
    assert not runrecord.committed("/etc/hosts", tmp_path)  # outside the project
    (tmp_path / "a.json").write_text("two\n")
    assert not runrecord.committed(tmp_path / "a.json", tmp_path)


# the one recount


def spread(n: int) -> list[rank.Ranked]:
    return [rank.Ranked(p, rank._tier(p), rank.Candidate(5000 + p, f"Co {p}", group="ABCD"[p % 4]))
            for p in range(1, n + 1)]  # fmt: skip


def test_the_recount_states_its_counts_and_never_asks_for_more():
    count = me.recount_v2(spread(22), {5001}, [(5002, 5003)])  # 21 eligible, 20 businesses
    assert count.status == "met" and count.figures == {
        "eligible": 21, "businesses": 20, "counted": 20, "counted_without_the_rule": 21,
        "counted_with_mergers_joined": 20, "needed": 20}  # fmt: skip
    assert 5003 not in {r.candidate.cik for r in count.counted} and "amended design v2" in count.message
    short = me.recount_v2(spread(22), {5001}, [(5002, 5003), (5004, 5005)])
    assert (short.status, len(short.counted), short.next_tier) == ("spent", 19, "")
    assert (short.figures["counted"], short.figures["counted_without_the_rule"]) == (19, 21)  # the actual count
    assert "19 count under the one-third cap, 20 needed (21 without the one-business rule" in short.message
    assert "G4 stays failed" in short.message and "release" not in short.message
    kept = me.recount_v2(spread(21), {5002}, [(5002, 5003)])  # the parent is not eligible: the subsidiary counts
    assert kept.status == "met" and 5003 in {r.candidate.cik for r in kept.counted}


def test_joined_mergers_are_information_only(monkeypatch):
    monkeypatch.setattr(groups, "MERGED", [(5004, 5005)])
    count = me.recount_v2(spread(20), set(), [])
    assert count.status == "met" and {5004, 5005} <= {r.candidate.cik for r in count.counted}
    assert count.figures["counted_with_mergers_joined"] == 19


def test_the_committed_register_is_the_approved_one():
    assert filings.require_approved(groups.REGISTER, filings.APPROVALS_V2)
    assert groups.read() == [(1091667, 1271833), (1581990, 1070423)]


def test_the_mergers_are_on_the_list_and_not_in_the_register():
    places = {int(r["cik"]): r["name"] for r in filings.read_ranked(filings.RANKED_V2)}
    pairs = groups.read()
    assert all(c in places for pair in [*pairs, *groups.MERGED] for c in pair)
    assert not {c for pair in pairs for c in pair} & {c for pair in groups.MERGED for c in pair}


# the commands


def files(tmp_path: Path, approve=("ranked.csv", "groups.csv")) -> list[str]:
    fields = filings.RANKED_V2.read_text().splitlines()[0].split(",")
    ranked = [dict.fromkeys(fields, "") | {"status": "verified"} | r for r in listed()]
    with open(tmp_path / "ranked.csv", "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(ranked)
    (tmp_path / "groups.csv").write_text(
        ",".join(groups.FIELDS) + "\n5002,Co 2,5003,Co 3,0000005002-26-000001,consolidates it\n"
    )
    with open(tmp_path / "approved.csv", "w", newline="") as fh:
        out = csv.writer(fh, lineterminator="\n")
        out.writerow(filings.APPROVAL_FIELDS)
        for name in approve:
            digest = hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
            out.writerow([name, digest, "Guohuan", "2026-12-21", "D-0"])
    (tmp_path / "defects.csv").write_text(",".join(admit.DEFECT_FIELDS) + "\n")
    (tmp_path / "reviews.csv").write_text(",".join(admit.REVIEW_FIELDS) + "\n")
    (tmp_path / "tax.json").write_text("{}")
    return ["--design", "v2", "--ranked", str(tmp_path / "ranked.csv"), "--approvals", str(tmp_path / "approved.csv"),
            "--groups", str(tmp_path / "groups.csv"), "--defects", str(tmp_path / "defects.csv"),
            "--reviews", str(tmp_path / "reviews.csv"), "--manifest", str(tmp_path / "tax.json")]  # fmt: skip


@pytest.fixture
def clean(monkeypatch):
    state = {"state": "clean", "commit": "c" * 40, "dirty_paths": []}
    monkeypatch.setattr(runrecord, "code_version", lambda *a: state)
    monkeypatch.setattr(cli.xbrl_taxonomy, "verify", lambda *a: [])
    return state


def test_the_gate_command_records_the_design_and_the_register(monkeypatch, tmp_path, clean, capsys):
    package = tmp_path / "x__0000005001-26-000001-xbrl.zip"
    package.write_bytes(b"zip")
    faked(monkeypatch, zipped=package)
    monkeypatch.setattr(admit, "rows", lambda outcome: [])
    out = tmp_path / "round7.csv"
    assert cli.main(["universe", "gate", *files(tmp_path), "--write", str(out)]) == 0
    record = json.loads(out.with_suffix(".manifest.json").read_text())
    assert record["design"] == "v2" and record["outcome"]["judged"] == 170
    assert record["groups"]["sha256"] == hashlib.sha256((tmp_path / "groups.csv").read_bytes()).hexdigest()
    assert record["groups"]["pairs"] == [[5002, 5003]]  # what the recount checks that none was removed from
    assert "through" not in record and "170 of 170 released issuers admitted" in capsys.readouterr().out


@pytest.mark.parametrize("case", ["dirty", "unknown", "no register", "register", "list", "through"])
def test_the_gate_command_refuses_v2_without_its_conditions(monkeypatch, tmp_path, clean, capsys, case):
    faked(monkeypatch)
    judged = []
    monkeypatch.setattr(admit, "judge", lambda *a, _judge=admit.judge, **k: judged.append(1) or _judge(*a, **k))
    args = files(tmp_path, {"register": ["ranked.csv"], "list": ["groups.csv"]}.get(case, ["ranked.csv", "groups.csv"]))
    said = {"dirty": "clean commit only; the checkout is dirty", "unknown": "the checkout is unknown",
            "no register": "needs the register of groups", "register": "groups.csv", "list": "ranked.csv",
            "through": "always judges every tier"}[case]  # fmt: skip
    if case in ("dirty", "unknown"):
        clean["state"] = case
    elif case == "no register":
        args[args.index("--groups") + 1] = str(tmp_path / "none.csv")
    elif case == "through":
        args += ["--through", "reserve 4"]
    assert cli.main(["universe", "gate", *args, "--write", str(tmp_path / "out.csv")]) == cli.EXIT_NOT_FOUND
    assert said in capsys.readouterr().err and not (tmp_path / "out.csv").exists()
    assert bool(judged) == (case == "through")


def test_the_gate_command_refuses_a_v2_round_that_missed_an_issuer(monkeypatch, tmp_path, clean, capsys):
    short = admit.Outcome([admit.Judged(p, None) for p in listed()[:-1]], [], "spent", "", design="v2")
    monkeypatch.setattr(admit, "judge", lambda *a, **k: short)
    assert cli.main(["universe", "gate", *files(tmp_path), "--write", str(tmp_path / "o.csv")]) == cli.EXIT_NOT_FOUND
    assert "169 issuers judged, not exactly the 170" in capsys.readouterr().err and not (tmp_path / "o.csv").exists()


def test_a_v2_round_never_writes_over_a_record(monkeypatch, tmp_path, clean, capsys):
    faked(monkeypatch)
    for name in ("round6.csv", "round6.manifest.json"):
        old = tmp_path / name
        old.write_text("v1's frozen record")
        assert cli.main(["universe", "gate", *files(tmp_path), "--write", str(tmp_path / "round6.csv")]) != 0
        assert f"{name} exists" in capsys.readouterr().err and old.read_text() == "v1's frozen record"
        old.unlink()


def test_v2_uses_its_own_list_only_when_named(monkeypatch, clean):
    seen = []
    monkeypatch.setattr(filings, "require_approved", lambda path, approvals: seen.append((path, approvals)))
    monkeypatch.setattr(filings, "read_ranked", lambda path: [])
    for design in ("v1", "v2"):
        args = SimpleNamespace(design=design, ranked=filings.RANKED, approvals=filings.APPROVALS)
        cli._design_list(args, judging=False)
    assert seen == [(filings.RANKED, filings.APPROVALS), (filings.RANKED_V2, filings.APPROVALS_V2)]


def watch(monkeypatch, tmp_path, *extra, n=22, listed_=None, record=None, **world) -> tuple[int, list[dict]]:
    """One `monitor watchlist --design v2` over a faked gate, its committed round and a run log holding v1's recount."""
    outcome, _ = monitor_world(monkeypatch, tmp_path, n=n, **world)
    outcome.design = "v2"
    log = tmp_path / "log.jsonl"
    monkeypatch.setattr(runlog, "LOG", log)
    if not log.exists():
        first = runlog.evidence("monitor watchlist", 47111, date(2026, 11, 28), {}, {}, {"exit": 4}, log=log)
        monkeypatch.setattr(recount, "V1_RECOUNT", first)
        monkeypatch.setattr(recount, "V1_RESULT", runlog.read_log(log)[0]["result_sha256"])
    monkeypatch.setattr(runrecord, "committed", lambda path: Path(path).name == "round7.json")
    monkeypatch.setattr(admit, "issuer_records", lambda o: [{"cik": int(j.place["cik"]), "verdict": j.verdict}
                                                            for j in o.judged])  # fmt: skip
    ranked = [{"cik": str(9001 + i)} for i in range(listed_ or n)]
    monkeypatch.setattr(cli.universe_filings, "read_ranked", lambda *a: ranked)
    (tmp_path / "groups.csv").write_text(
        ",".join(groups.FIELDS) + "\n9004,Co 4,9005,Co 5,0000009004-26-000001,consolidates it\n"
    )
    sha = lambda p: {"sha256": hashlib.sha256(Path(p).read_bytes()).hexdigest()}  # noqa: E731
    good = {"design": "v2", "outcome": {"status": "met"}, "code": {"state": "clean"},
            "ranked": sha(filings.RANKED_V2), "defects": sha(admit.DEFECTS),
            "taxonomy_manifest": sha(cli.xbrl_taxonomy.MANIFEST), "groups": {"pairs": [[9004, 9005]]},
            "issuers": admit.issuer_records(outcome)}  # fmt: skip
    (tmp_path / "round7.json").write_text(json.dumps(good | (record or {})))
    args = ["monitor", "watchlist", "--design", "v2", "--groups", str(tmp_path / "groups.csv"),
            "--round", str(tmp_path / "round7.json")]  # fmt: skip
    code = cli.main([*args, *(extra or ("--log", str(log), "--write", str(tmp_path / "w.csv")))])
    return code, list(runlog.read_log(log))[1:]


def test_the_v2_recount_is_logged_once_then_shown_from_the_log(monkeypatch, tmp_path, clean, capsys):
    code, (entry,) = watch(monkeypatch, tmp_path, unassessable=(9001,))
    result, first = entry["result"], capsys.readouterr().out
    assert code == 0 and result["design"] == "v2" and result["count"]["status"] == "met"
    figures = result["count_figures"]
    assert (figures["eligible"], figures["businesses"], figures["counted"]) == (21, 20, 20)
    assert result["groups"] == [[9004, 9005]] and not {9001, 9005} & set(result["count"]["counted"])
    assert {r["counted"] for r in result["rows"] if r["cik"] == "9005"} == {"no"}
    assert "Hershey (reference)" in first and result["count"]["message"] in first
    written = (tmp_path / "w.csv").read_text()
    (tmp_path / "w.csv").unlink()
    judged = []
    code, entries = watch(monkeypatch, tmp_path, unassessable=(9001, 9002))  # a different world, never judged
    monkeypatch.setattr(admit, "judge", lambda *a, **k: judged.append(1))
    again = capsys.readouterr().out
    assert code == 0 and len(entries) == 1 and "already logged and stands" in again
    assert result["count"]["message"] in again and (tmp_path / "w.csv").read_text() == written
    log = tmp_path / "log.jsonl"
    first, logged = log.read_text().splitlines()  # an edited name cannot hide the recount and bring a second one (BAP1)
    log.write_text(first + "\n" + logged.replace('"command": "monitor watchlist"', '"command": "monitor watch"') + "\n")
    (tmp_path / "w.csv").unlink()
    code, entries = watch(monkeypatch, tmp_path, unassessable=(9001,))
    assert code == cli.EXIT_NOT_FOUND and len(entries) == 1
    assert "the line no longer matches its id" in capsys.readouterr().err


def test_a_short_v2_recount_is_the_result_too(monkeypatch, tmp_path, clean, capsys):
    code, (entry,) = watch(monkeypatch, tmp_path, unassessable=(9001, 9002))
    assert code == cli.EXIT_QA_FAILED and entry["result"]["count"]["status"] == "spent"
    assert len(entry["result"]["count"]["counted"]) == entry["result"]["count_figures"]["counted"] == 19
    assert "the search ends" in capsys.readouterr().out


def failing(name: str):
    def fail(*a, **k):
        raise RuntimeError(name)

    return fail


@pytest.mark.parametrize("case", ["cross-check", "S7", "changed", "log write", "crash"])
def test_a_run_that_fails_before_the_log_shows_no_count_and_spends_nothing(monkeypatch, tmp_path, clean, capsys, case):
    with monkeypatch.context() as m:
        real_world = monitor_world

        def broken(m_, path, **k):
            made = real_world(m_, path, **k)
            if case == "cross-check":
                bad = SimpleNamespace(passed=False)
                m_.setattr(cli, "_hershey_check", lambda args: ([bad], 2025, {}))
            elif case == "S7":
                s7 = {"checks": [{"year": "latest", "fiscal_year": 2025, "monitor": "1", "m1": "2", "equal": False}],
                      "by_hand": "cleared", "engine": "cleared"}  # fmt: skip
                m_.setattr(cli, "_hershey_s7", lambda args, s: s7)
            elif case == "changed":
                states = iter([clean, clean, clean | {"commit": "d" * 40}])  # changed just before the line
                m_.setattr(runrecord, "code_version", lambda *a: next(states))
            elif case == "crash":
                m_.setattr(me, "csv_rows", failing("crash"))
            return made

        m.setitem(globals(), "monitor_world", broken)
        if case == "log write":
            m.setattr(cli, "_evidence", lambda *a, **k: cli.EXIT_QA_FAILED)
        if case == "crash":
            with pytest.raises(RuntimeError, match="crash"):
                watch(m, tmp_path)
            entries = list(runlog.read_log(tmp_path / "log.jsonl"))[1:]
        else:
            code, entries = watch(m, tmp_path)
            assert code == cli.EXIT_QA_FAILED
        said = capsys.readouterr()
    assert entries == [] and not (tmp_path / "w.csv").exists()
    assert "count under" not in said.out + said.err and "eligible" not in said.out + said.err
    if case != "crash":
        assert "the one recount is not spent" in said.err
    why = {"cross-check": "a Hershey check fails", "S7": "a Hershey check fails", "changed": "the checkout changed"}
    assert why.get(case, "") in said.err


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"design": "v1"}, "not a finished design v2 round"),
        ({"outcome": {"status": "download"}}, "not a finished design v2 round"),
        ({"code": {"state": "dirty"}}, "did not run from a clean commit"),
        ({"defects": {"sha256": "0" * 64}}, "defects is not the file the gate round read"),
        ({"groups": {"pairs": [[9004, 9005], [9006, 9007]]}}, "pairs removed from the register"),
        (
            {"issuers": [{"cik": 9001 + i, "verdict": "fail" if i == 3 else "admitted"} for i in range(22)]},
            "judged differently from the gate round: 9004",
        ),
        ({"issuers": []}, "judged differently from the gate round: their number"),
    ],
)
def test_the_recount_must_repeat_the_committed_gate_round(monkeypatch, tmp_path, clean, capsys, change, said):
    code, entries = watch(monkeypatch, tmp_path, record=change)
    assert code == cli.EXIT_NOT_FOUND and entries == [] and said in capsys.readouterr().err


def test_only_a_clearance_given_after_the_round_may_differ():
    row = lambda verdict, **k: {"cik": 1, "verdict": verdict, **k}  # noqa: E731
    assert recount._same(row("review"), row("review")) and recount._same(row("review"), row("cleared"))
    assert not recount._same(row("cleared"), row("review"))  # a clearance taken back
    assert not recount._same(row("fail"), row("cleared"))
    assert not recount._same(row("review", zips=[1]), row("cleared", zips=[2]))


@pytest.mark.parametrize("case", [
    "no log", "other log", "missing log", "new log", "other result", "locked", "two entries", "log as output",
    "output exists", "earlier date", "not all judged", "undecided", "no round", "round not committed",
])  # fmt: skip
def test_the_v2_recount_is_refused_without_its_conditions(monkeypatch, tmp_path, clean, capsys, case):
    log = tmp_path / "log.jsonl"
    extra, kw = (), {}
    if case == "no log":
        extra = ("--rules", "data/curated/monitor_rules.csv")
    elif case == "other log":
        extra = ("--log", str(tmp_path / "other.jsonl"))
    elif case == "missing log":
        monkeypatch.setattr(cli.Path, "is_file", lambda self, _was=Path.is_file: self != log and _was(self))
    elif case == "new log":  # a log without v1's last recount is not the project's
        monkeypatch.setattr(runlog, "evidence", lambda *a, _was=runlog.evidence, **k: _was(*a, **k) and "f" * 64)
    elif case == "other result":  # the right entry id over another result
        monkeypatch.setattr(runlog, "evidence_of", lambda entry, log: {"result_sha256": "0" * 64})
    elif case == "log as output":
        extra = ("--log", str(log), "--write", str(log))
    elif case == "output exists":
        (tmp_path / "w.csv").write_text("a frozen record")
    elif case == "round not committed":
        (tmp_path / "other.json").write_text("{}")
        extra = ("--log", str(log), "--round", str(tmp_path / "other.json"))
    elif case == "locked":
        holder = open(tmp_path / "design_v2_recount.lock", "a")  # noqa: SIM115
        fcntl.flock(holder, fcntl.LOCK_EX)
    elif case == "two entries":
        monkeypatch.setattr(runlog, "verified", lambda path, _was=runlog.verified: (
            *_was(path), *[{"command": "monitor watchlist", "result": {"design": "v2"}}] * 2))  # fmt: skip
    elif case == "earlier date":
        extra = ("--log", str(log), "--as-of", "2026-06-30")
    elif case == "not all judged":
        kw = {"listed_": 23}
    elif case == "undecided":
        monkeypatch.setattr(admit, "undecided", lambda outcome, reviews: ["9007"])
    else:
        extra = ("--log", str(log), "--round", str(tmp_path / "none.json"))
    code, _ = watch(monkeypatch, tmp_path, *extra, **kw)
    said = {"other result": "is not the one recorded in D-216", "log as output": "log.jsonl exists",
            "output exists": "w.csv exists", "round not committed": "other.json is not committed",
            "no log": "give --log", "other log": "give --log", "missing log": "is missing",
            "new log": "no recorded result", "locked": "another design v2 run is using the run log",
            "two entries": "there may be only one", "earlier date": "at the cutoff 2026-11-28 only",
            "not all judged": "not exactly the 23", "undecided": "not decided yet: CIK 9007",
            "no round": "none.json is not committed"}[case]  # fmt: skip
    assert code == cli.EXIT_NOT_FOUND and said in capsys.readouterr().err
    monkeypatch.undo()
    assert not any(e["result"].get("design") == "v2" for e in runlog.read_log(log))
