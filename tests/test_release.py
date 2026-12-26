"""The release screening (M6 increment 1, D-233): synthetic folders, then this repository's own rules."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from public_copy import PRIVATE as LEFT_OUT
from public_copy import PUBLIC_COPY, is_public_copy

from aegis import cli, release, runrecord
from aegis.release import HOLD, PRIVATE, SHIP, Rule


def rule(path, decision=SHIP):
    return Rule(path, decision, "synthetic", "a reason")


def tree(root: Path, **files: str) -> list[str]:
    names = []
    for name, text in files.items():
        path = root / name.replace("__", "/").replace("_md", ".md").replace("_py", ".py")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        names.append(path.relative_to(root).as_posix())
    return sorted(names)


def test_every_file_needs_exactly_one_decision_and_an_exact_path_wins(tmp_path):
    names = tree(tmp_path, src__a_py="x = 1\n", src__sub__b_py="y = 2\n", docs__log_md="notes\n", new_md="?\n")
    rules = [rule("src/*"), rule("src/sub/b.py", HOLD), rule("docs/*", PRIVATE)]
    got = release.check(tmp_path, rules, names)
    assert got.problems == ["new.md: no rule"]
    assert {n: r.decision for n, r in got.decided.items()} == {
        "src/a.py": SHIP, "src/sub/b.py": HOLD, "docs/log.md": PRIVATE}  # fmt: skip
    assert got.counts() == {SHIP: 1, HOLD: 1, PRIVATE: 1}
    clash = release.check(tmp_path, [*rules, rule("*.py"), rule("new.md")], names)
    assert clash.problems == ["src/a.py: more than one rule: src/*, *.py"]


def test_a_ship_rule_must_match_a_file_but_a_private_one_need_not(tmp_path):
    """The private files are absent from the release itself, where this check runs too."""
    names = tree(tmp_path, a_md="x\n")
    got = release.check(tmp_path, [rule("a.md"), rule("gone.md"), rule("log.md", PRIVATE)], names)
    assert got.problems == ["gone.md: a ship rule that matches no file"]


FINDINGS = {
    "a home or temporary folder": ["/Us" + "ers/someone/x", "/ho" + "me/someone/x", "/private/" + "tmp/x",
                                   "C:\\Us" + "ers\\someone", "d:/us" + "ers/someone"],
    "an email address": ["write to someone" + "@mail.com", "a.b" + "@sub.host.org."],
    "an agent or session id": ["01234567-89ab-" + "cdef-0123-456789abcdef", "m-" + "0123456789ab",
                               "local_" + "01234567"],
    "a key or password": ["API_KEY=" + "a1b2c3d4e5f6a7b8c9", "token: '" + "abcdefghijklmnop1234'", "sk-" + "a" * 20,
                          "export FRED_API" + "_KEY=" + "a1b2c3d4e5f6a7b8", '{"api_' + 'key": "' + 'abcdefghij123456"}',
                          "the old one was " + "0123456789abcdef" * 2, '["' + "0123456789abcdef" * 2 + '","second"]'],
    "another private project": ["AlphaLab" + "-Corporate"],
}  # fmt: skip


@pytest.mark.parametrize(("what", "text"), [(k, t) for k, ts in FINDINGS.items() for t in ts])
def test_a_private_detail_in_a_shipped_file_is_named_by_line_and_never_shown(tmp_path, what, text):
    names = tree(tmp_path, a_md=f"fine\n{text}\n")
    got = release.check(tmp_path, [rule("a.md")], names)
    assert got.problems == [f"a.md:2: {what}"] and text not in " ".join(got.problems)
    assert release.check(tmp_path, [rule("a.md", HOLD)], names).problems == got.problems  # a hold ends one day
    assert release.check(tmp_path, [rule("a.md", PRIVATE)], names).problems == []


@pytest.mark.parametrize("text", ["test@example.invalid", "me@example.com", "@pytest.mark.x", "AlphaLab", "local_only",
                                  "20261205T000451.857035Z-2d27eb8adf0c", "the private/tmp note",
                                  '[["' + "0123456789abcdef" * 2 + '",2026,"us-gaap"'])  # fmt: skip
def test_examples_and_ordinary_text_are_not_findings(tmp_path, text):
    assert release.check(tmp_path, [rule("a.md")], tree(tmp_path, a_md=text + "\n")).problems == []


def prices(tmp_path, *closes) -> Path:
    path = tmp_path / "prices.csv"
    path.write_text("cik,price_date,close\n" + "".join(f"1,2026-01-02,{c}\n" for c in closes))
    return path


def test_a_typed_close_is_found_as_a_number_only_and_not_checked_without_the_local_input(tmp_path):
    closes = release.typed_closes(prices(tmp_path, "123.40", "77"))
    assert closes == {"123.4", "77"} and release.typed_closes(tmp_path / "none.csv") == set()
    text = "at $123.40 today\n9,2026-01-02,123.4,USD\n1123.4 123.45 123.4.1\n77.00\n77.5 177 0.77\n"
    names = tree(tmp_path, a_md=text)
    got = release.check(tmp_path, [rule("a.md")], names, closes)
    assert got.problems == [f"a.md:{n}: a locally typed closing price" for n in (1, 2, 4)] and got.prices_checked
    without = release.check(tmp_path, [rule("a.md")], names)
    assert without.problems == [] and not without.prices_checked


@pytest.mark.parametrize("typed", [["5.5", "nan"], ["5.5", "inf"], ["5.5", "0"], ["5.5", ""], []])
def test_a_price_input_with_a_row_that_gives_no_price_is_refused(tmp_path, typed):
    with pytest.raises(ValueError, match="every row needs a usable close"):
        release.typed_closes(prices(tmp_path, *typed))


def test_a_file_s_name_is_read_too(tmp_path):
    names = tree(tmp_path, **{"write-to-someone" + "@mail.com_md": "x\n"})
    got = release.check(tmp_path, [rule("*")], names)
    assert got.problems == [f"{names[0]}: an email address in its name"]


def test_a_typed_close_may_stay_in_a_held_file(tmp_path):
    names = tree(tmp_path, a_md="closed at 77.5\n")
    assert release.check(tmp_path, [rule("a.md", HOLD)], names, {"77.5"}).problems == []


def test_a_file_that_is_not_text_ships_only_as_the_reviewed_bytes(tmp_path):
    (tmp_path / "img").mkdir()
    (tmp_path / "img/a.png").write_bytes(b"\x89PNG\xff\xfe\x00")
    (tmp_path / "img/b.bin").write_bytes(b"plain letters and a \x00")
    names = ["img/a.png", "img/b.bin"]
    said = "not text, so its rule must give the SHA-256 of the reviewed file"
    assert release.check(tmp_path, [rule("img/*")], names).problems == [f"{n}: {said}" for n in names]
    reviewed = [Rule(n, SHIP, "synthetic", "a picture", hashlib.sha256((tmp_path / n).read_bytes()).hexdigest())
                for n in names]  # fmt: skip
    assert release.check(tmp_path, reviewed, names).problems == []
    (tmp_path / "img/a.png").write_bytes(b"\x89PNG\xff\xfe\x01")  # changed after the review
    assert release.check(tmp_path, reviewed, names).problems == [f"img/a.png: {said}"]


def test_a_number_that_equals_a_typed_close_stays_only_in_the_exact_reviewed_file(tmp_path):
    names = ["a.json", "b.json"]
    for name in names:
        (tmp_path / name).write_text('{"reported": 77.5}\n')
    sha = hashlib.sha256((tmp_path / "a.json").read_bytes()).hexdigest()
    reviewed = Rule("a.json", SHIP, "synthetic", "reported facts", sha, "a reported number")
    unexplained = Rule("b.json", SHIP, "synthetic", "reported facts", sha)  # a hash alone does not excuse the number
    got = release.check(tmp_path, [reviewed, unexplained], names, {"77.5"})
    assert got.problems == ["b.json:1: a locally typed closing price"]
    (tmp_path / "a.json").write_text('{"reported": 77.5, "typed": 77.5}\n')  # changed after the review
    changed = "a.json: not the reviewed file whose SHA-256 its rule gives"
    assert release.check(tmp_path, [reviewed], ["a.json"], {"77.5"}).problems == [
        changed, *["a.json:1: a locally typed closing price"] * 2]  # fmt: skip
    (tmp_path / "a.json").write_text("write-to-someone" + "@mail.com\n")
    private = Rule(
        "a.json", SHIP, "synthetic", "x", hashlib.sha256((tmp_path / "a.json").read_bytes()).hexdigest(), "x"
    )
    assert release.check(tmp_path, [private], ["a.json"]).problems == ["a.json:1: an email address"]  # never excused


@pytest.mark.parametrize("entry", ["equal_numbers", "long_decimals"])
def test_the_two_exceptions_need_the_hash_of_the_reviewed_file(tmp_path, entry):
    rules = tmp_path / "release.toml"
    row = f'[[file]]\npath = "a"\ndecision = "ship"\nsource = "x"\nwhy = "x"\n{entry} = "reported"\n'
    rules.write_text(row)
    with pytest.raises(ValueError, match="only in the exact file"):
        release.read_rules(rules)
    rules.write_text(row + f'sha256 = "{"0" * 64}"\n')
    assert getattr(release.read_rules(rules)[0], entry) == "reported"


LONG = "0." + "0707069513014857" * 2  # 32 digits after the point, as in a key
KEY = "0123456789abcdef" * 2


def test_a_long_decimal_may_stay_only_where_it_fills_its_field_of_the_named_column(tmp_path):
    def found(text, column="share", reviewed=True, closes=frozenset()):
        (tmp_path / "a.csv").write_text(text)
        sha256 = hashlib.sha256(text.encode() if reviewed else b"another file").hexdigest()
        rules = [Rule("a.csv", SHIP, "synthetic", "x", sha256, long_decimals=column)]
        return release.check(tmp_path, rules, ["a.csv"], closes).problems

    table = f'name,share,why\nx,{LONG},\n"y, z",-{LONG},"said ""so"",\nand so"\nz,{LONG},end'
    assert found(table) == []
    key = [f"a.csv:{line}: a key or password" for line in (2, 3, 5)]
    assert found(table, column="") == key  # no rule names a column
    assert found(table, column="why") == found(table, column="shares") == key  # another column, or none of this name
    assert found(table, reviewed=False) == ["a.csv: not the reviewed file whose SHA-256 its rule gives", *key]
    for hidden in (KEY, f"0.{KEY}", f"id.{KEY}", f"1.5 {KEY}", f'"{LONG}"', f"{LONG};", f"x{LONG}", f"{LONG}.1",
                   f'"a note, {LONG}, and more"'):  # fmt: skip
        assert found(f"name,share\nx,{hidden}\n") == key[:1], hidden  # a key, or no number that fills its field
    for other in (f'name,share\n"x,{LONG},y",1.5\n', f"name,share\n{LONG},1.5\n", f"name,share\nx,1.5,{LONG}\n"):
        assert found(other) == key[:1], other  # a comma inside quotation marks, another column, a column too many
    assert found(f'name,share\nx"y,{LONG}\n') == found(f'name,share\nx,{LONG}\nx"y,1.5\n') == key[:1]  # no plain CSV
    assert found("name,share\nann" + "@corp.test,1.5\n") == ["a.csv:2: an email address"]
    close = ["a.csv:2: a locally typed closing price"]
    assert found("name,share\nx,123.4\n", closes={"123.4"}) == close  # a price is never explained this way
    assert found(f"name,share\n123.4,{LONG}\n", closes={"123.4"}) == close


def test_the_one_table_with_long_decimals_is_clean_apart_from_them():
    (rule,) = [r for r in release.read_rules() if r.long_decimals]
    assert (rule.path, rule.long_decimals) == ("data/public/powerbi_v2/fact_treasury.csv", "value_text")
    text = Path(rule.path).read_text()
    assert release._found(text, set()) == [(2608, release.KEY), (2609, release.KEY)]
    assert "(lines 2608 and 2609)" in rule.why and release._found(text, set(), rule.long_decimals) == []


def test_a_link_is_refused_whatever_its_rule_says(tmp_path):
    names = tree(tmp_path, a_md="x\n")
    (tmp_path / "link.md").symlink_to("/etc/hosts")
    got = release.check(tmp_path, [rule("*")], [*names, "link.md"])
    assert got.problems == ["link.md: a link, not a file"] and list(got.decided) == ["a.md"]


def test_the_final_check_allows_no_hold_and_needs_the_typed_prices(tmp_path):
    names = tree(tmp_path, a_md="x\n", b_md="y\n")
    rules = [rule("a.md"), rule("b.md", HOLD)]
    assert release.check(tmp_path, rules, names).problems == []
    said = "the final check needs the typed closing prices, and there is no local price input"
    assert release.check(tmp_path, rules, names, final=True).problems == ["b.md: still on hold", said]
    assert release.check(tmp_path, [rule("*")], names, {"123.4"}, final=True).problems == []


def test_only_a_final_check_without_a_problem_gives_files_to_ship(tmp_path):
    names = tree(tmp_path, a_md="x\n", log_md="y\n")
    rules = [rule("a.md"), rule("log.md", PRIVATE)]
    assert release.shipped(release.check(tmp_path, rules, names, {"123.4"}, final=True)) == ["a.md"]
    for refused in (release.check(tmp_path, rules, names, {"123.4"}), release.check(tmp_path, rules, names, final=True),
                    release.check(tmp_path, rules[:1], names, {"123.4"}, final=True)):  # fmt: skip
        with pytest.raises(ValueError, match="nothing ships"):
            release.shipped(refused)


@pytest.mark.parametrize(("row", "said"), [
    ('path = "a"\ndecision = "yes"\nsource = "s"\nwhy = "w"', "the decision is 'yes'"),
    ('path = "a"\ndecision = "ship"\nsource = " "\nwhy = "w"', "needs its source and its reason"),
    ('path = "a"\ndecision = "ship"\nsource = "s"\nwhy = "w"\n[[file]]\npath = "a"\ndecision = "hold"\nsource = "s"\n'
     'why = "w"', "listed twice: a"),
])  # fmt: skip
def test_a_malformed_rule_is_refused(tmp_path, row, said):
    path = tmp_path / "rules.toml"
    path.write_text(f"[[file]]\n{row}\n")
    with pytest.raises(ValueError, match=said):
        release.read_rules(path)


# this repository


def in_a_checkout() -> bool:
    done = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return done.returncode == 0 and Path(done.stdout.strip()) == Path.cwd()


def test_new_files_count_before_they_are_committed_and_ignored_or_deleted_ones_do_not(tmp_path):
    def git(*args):
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    tree(tmp_path, a_md="x\n", gone_md="x\n", log_md="x\n")
    (tmp_path / ".gitignore").write_text("log.md\n")
    (tmp_path / "broken.md").symlink_to("nowhere")
    git("add", "a.md", "gone.md")
    (tmp_path / "gone.md").unlink()
    (tmp_path / "new.md").write_text("x\n")
    assert release.files(tmp_path) == [".gitignore", "a.md", "broken.md", "new.md"]


@pytest.mark.skipif(not in_a_checkout(), reason="git lists the files, and this is not a checkout")
def test_this_repository_has_a_decision_for_every_file_and_ships_nothing_private(capsys):
    code = cli.main(["release", "check"])
    said = capsys.readouterr()
    assert code == 0, said.out + said.err
    assert "0 problems" in said.out and f" 0 hold, {0 if PUBLIC_COPY else len(LEFT_OUT)} private\n" in said.out
    assert ("RUN_SUMMARY.md" in said.out) is not PUBLIC_COPY


def test_the_command_fails_on_a_problem(tmp_path, monkeypatch, capsys):
    rules = tmp_path / "rules.toml"
    rules.write_text('[[file]]\npath = "a.md"\ndecision = "ship"\nsource = "s"\nwhy = "w"\n')
    monkeypatch.setattr(release, "files", lambda root: ["a.md", "b.md"])
    (tmp_path / "a.md").write_text("x\n")
    code = cli.main(["release", "check", "--root", str(tmp_path), "--rules", str(rules)])
    assert code == cli.EXIT_QA_FAILED and "b.md: no rule" in capsys.readouterr().out
    assert cli.main(["release", "check", "--root", str(tmp_path), "--rules", str(tmp_path / "no.toml")]) == 1


def test_the_command_passes_the_final_flag_on(tmp_path, monkeypatch, capsys):
    rules = tmp_path / "rules.toml"
    typed = prices(tmp_path, "5.5")
    row = '[[file]]\npath = "a.md"\ndecision = "hold"\nsource = "s"\nwhy = "w"\n'
    rules.write_text(f'prices_sha256 = "{hashlib.sha256(typed.read_bytes()).hexdigest()}"\n{row}')
    monkeypatch.setattr(release, "files", lambda root: ["a.md"])
    (tmp_path / "a.md").write_text("x\n")
    asked = ["release", "check", "--root", str(tmp_path), "--rules", str(rules), "--prices", str(typed)]
    assert cli.main(asked) == 0
    assert cli.main([*asked, "--final"]) == cli.EXIT_QA_FAILED and "a.md: still on hold" in capsys.readouterr().out
    prices(tmp_path, "5.5", "6.5")  # another price input than the one the rules name
    assert cli.main(asked) == 0
    assert cli.main([*asked, "--final"]) == 1 and "not the price input the rules name" in capsys.readouterr().err


# the export (M6 increment 8, D-245)


def checked(root, names, *rules, final=True):
    return release.check(root, list(rules), names, {"123.4"}, final=final)


def test_an_export_copies_the_shipped_files_alone_byte_for_byte(tmp_path):
    root, out = tmp_path / "checkout", tmp_path / "new" / "copy"
    names = tree(root, a_md="x\n", log_md="private\n", src__sub__run_py="print(1)\n", _hidden="y\r\n")
    (root / "p.bin").write_bytes(b"\x89\xff\x00\r\n")
    (root / "src/sub/run.py").chmod(0o700)
    (root / "a.md").chmod(0o600)
    (root / "not-listed.md").write_text("git does not list this file\n")
    reviewed = hashlib.sha256((root / "p.bin").read_bytes()).hexdigest()
    rules = [rule("a.md"), rule("log.md", PRIVATE), rule("src/*"), rule("_hidden"),
             Rule("p.bin", SHIP, "synthetic", "a picture", reviewed)]  # fmt: skip
    got = checked(root, [*names, "p.bin"], *rules)
    shipped = ["_hidden", "a.md", "p.bin", "src/sub/run.py"]
    assert release.export(root, got, out) == shipped == release.in_folder(out)
    assert all((out / n).read_bytes() == (root / n).read_bytes() for n in shipped)
    modes = {n: (out / n).stat().st_mode & 0o777 for n in shipped}
    assert modes == {"_hidden": 0o644, "a.md": 0o644, "p.bin": 0o644, "src/sub/run.py": 0o755}


def test_an_export_needs_a_final_check_and_a_new_folder_outside_the_checkout(tmp_path):
    root = tmp_path / "checkout"
    names = tree(root, a_md="x\n")
    good = checked(root, names, rule("a.md"))
    with pytest.raises(ValueError, match="nothing ships"):
        release.export(root, checked(root, names, rule("a.md"), final=False), tmp_path / "out")
    with pytest.raises(ValueError, match="nothing ships"):
        release.export(root, checked(root, names, rule("a.md", HOLD)), tmp_path / "out")
    (tmp_path / "empty").mkdir()
    (tmp_path / "nowhere").symlink_to(tmp_path / "gone")
    for there in ("empty", "nowhere"):
        with pytest.raises(ValueError, match="is there already"):
            release.export(root, good, tmp_path / there)
    (tmp_path / "door").symlink_to(root)
    for inside in (root / "out", tmp_path / "door" / "out", tmp_path / "x" / ".." / "checkout" / "out"):
        with pytest.raises(ValueError, match="is inside the checkout"):
            release.export(root, good, inside)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["checkout", "door", "empty", "nowhere"]
    assert release.in_folder(root) == ["a.md"]


def test_only_a_copy_without_any_private_file_counts_as_the_public_one(tmp_path):
    """A test may skip there for a file that is left out; where only one of them is lost, it must fail."""
    tree(tmp_path, a_md="x\n", b_md="y\n")
    assert is_public_copy(tmp_path, ["gone.md", "lost.md"])
    assert not is_public_copy(tmp_path, ["gone.md", "b.md"]) and not is_public_copy(tmp_path, ["a.md", "b.md"])


def test_every_file_and_link_of_a_folder_is_seen(tmp_path):
    tree(tmp_path, a__b_md="x\n", _x="y\n")
    (tmp_path / "to-a-folder").symlink_to(tmp_path / "a")
    (tmp_path / "to-nothing").symlink_to("gone")
    (tmp_path / "empty").mkdir()
    assert release.in_folder(tmp_path) == ["_x", "a/b.md", "to-a-folder", "to-nothing"]


def test_a_folder_that_cannot_be_read_stops_the_search(tmp_path, monkeypatch):
    """Passed over in silence, it could hold anything (Codex BBG1)."""
    tree(tmp_path, a__b_md="x\n", c_md="y\n")
    real = os.scandir

    def closed(at):
        if Path(at).name == "a":
            raise PermissionError(13, "Permission denied", str(at))
        return real(at)

    monkeypatch.setattr(os, "scandir", closed)
    with pytest.raises(PermissionError):
        release.in_folder(tmp_path)
    with pytest.raises(FileNotFoundError):
        release.in_folder(tmp_path / "gone")


def git(root, *words):
    return subprocess.run(["git", *words], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def as_saved(root, *names):
    """What git holds for these files, without a commit: the tree that a commit would name."""
    git(root, "init", "-q")
    git(root, "add", "--", *names)
    return git(root, "write-tree")


def test_a_copy_is_compared_file_by_file_with_what_git_saved(tmp_path):
    """The rules cannot see it when a file is too many or too few under a rule for a whole folder (Codex BBG1)."""
    root, out = tmp_path / "checkout", tmp_path / "copy"
    names = tree(root, src__a_py="1\n", src__b_py="2\r\n", src__run_py="3\n", src__log_py="private\n")
    (root / "src/run.py").chmod(0o755)
    (root / "src/p.bin").write_bytes(b"\x00\xff\n")
    version = release.saved_version(root, as_saved(root, *names, "src/p.bin"))
    assert {n: kind for n, (kind, _) in version.items()} == {
        "src/a.py": "100644", "src/b.py": "100644", "src/log.py": "100644", "src/p.bin": "100644",
        "src/run.py": "100755"}  # fmt: skip
    assert version["src/a.py"][1] == git(root, "hash-object", "src/a.py")
    listed = ["src/a.py", "src/b.py", "src/p.bin", "src/run.py"]
    pixels = hashlib.sha256((root / "src/p.bin").read_bytes()).hexdigest()
    rules = [rule("src/*"), rule("src/log.py", PRIVATE), Rule("src/p.bin", SHIP, "synthetic", "a picture", pixels)]
    assert release.export(root, checked(root, [*names, "src/p.bin"], *rules), out) == listed
    assert release.differences(out, listed, version) == []

    def spoiled(change, undo):
        """What the rules say about a copy with one change, and what the comparison says."""
        change()
        by_rules = checked(out, release.in_folder(out), *rules).problems
        found = release.differences(out, listed, version)
        undo()
        assert release.differences(out, listed, version) == []
        return by_rules, found

    a, run, log = out / "src/a.py", out / "src/run.py", out / "src/log.py"
    lost, too_many = "src/a.py: on the list and not in the copy", "src/log.py: in the copy and not on the list"
    assert spoiled(a.unlink, lambda: a.write_bytes(b"1\n")) == ([], [lost])
    assert spoiled(lambda: log.write_text("private\n"), log.unlink) == ([], [too_many])
    other = "src/a.py: not as git saved it"
    assert spoiled(lambda: a.write_bytes(b"1\r\n"), lambda: a.write_bytes(b"1\n")) == ([], [other])
    assert spoiled(lambda: a.chmod(0o755), lambda: a.chmod(0o644)) == ([], [other])
    assert spoiled(lambda: run.chmod(0o644), lambda: run.chmod(0o755)) == ([], ["src/run.py: not as git saved it"])
    a.unlink()
    a.symlink_to(root / "src/a.py")  # a link to the right bytes is not the file
    assert release.differences(out, listed, version) == [other]
    (out / "src/new.py").write_text("4\n")
    assert release.differences(out, [*listed, "src/new.py"], version) == [other, "src/new.py: not as git saved it"]


@pytest.fixture
def saved(tmp_path, monkeypatch):
    """A small project as one saved version, with its rules and its local price input."""
    root = tmp_path / "project"
    tree(root, a_md="x\n", log_md="private\n")
    typed = prices(tmp_path, "5.5")
    row = '[[file]]\npath = "{}"\ndecision = "{}"\nsource = "s"\nwhy = "w"\n'
    (root / "configs").mkdir()
    (root / release.RULES).write_text(
        f'prices_sha256 = "{hashlib.sha256(typed.read_bytes()).hexdigest()}"\n'
        + row.format("a.md", "ship") + row.format("configs/release.toml", "ship") + row.format("log.md", "private")
    )  # fmt: skip
    (root / release.PRICES).parent.mkdir(parents=True)
    shutil.copy(typed, root / release.PRICES)
    state = {"state": "clean", "commit": as_saved(root, "a.md", "configs/release.toml", "log.md"), "dirty_paths": []}
    monkeypatch.chdir(root)
    monkeypatch.setattr(runrecord, "ROOT", root.resolve())
    monkeypatch.setattr(runrecord, "code_version", lambda: state)
    monkeypatch.setattr(release, "files", lambda at: ["a.md", "configs/release.toml", "log.md"])
    return root, state


def test_the_command_exports_one_saved_version_and_checks_the_copy(saved, tmp_path, capsys):
    out, version = tmp_path / "copy", saved[1]["commit"]
    assert cli.main(["release", "export", "--out", str(out)]) == 0
    assert capsys.readouterr().out == (
        f"{out}: 2 files of version {version}, 1 left out as private\n"
        "the copy compared with that version and checked again: 0 problems\n"
    )
    assert release.in_folder(out) == ["a.md", "configs/release.toml"]
    assert cli.main(["release", "export", "--out", str(out)]) == cli.EXIT_NOT_FOUND  # never into a folder that is there
    assert "is there already" in capsys.readouterr().err


@pytest.mark.parametrize("broken", ["dirty", "unknown", "elsewhere", "no prices", "other prices", "private detail"])
def test_the_command_exports_nothing_when_something_is_wrong(saved, tmp_path, monkeypatch, capsys, broken):
    root, state = saved
    code, said = cli.EXIT_NOT_FOUND, "a release is made of one saved version"
    if broken in ("dirty", "unknown"):
        state["state"] = broken
    elif broken == "elsewhere":
        monkeypatch.setattr(runrecord, "ROOT", tmp_path)
    elif broken == "no prices":
        (root / release.PRICES).unlink()
        code, said = cli.EXIT_QA_FAILED, "there is no local price input"
    elif broken == "other prices":
        prices(root / "data/local", "5.5", "6.5").rename(root / release.PRICES)
        said = "not the price input the rules name"
    else:
        (root / "a.md").write_text("write to someone" + "@mail.com\n")
        code, said = cli.EXIT_QA_FAILED, "a.md:1: an email address"
    assert cli.main(["release", "export", "--out", str(tmp_path / "copy")]) == code
    got = capsys.readouterr()
    assert said in got.out + got.err and "no export: " in got.out + got.err and not (tmp_path / "copy").exists()


def test_a_copy_that_is_not_the_release_fails_the_second_check(saved, tmp_path, monkeypatch, capsys):
    real = release.export

    def faulty(root, report, out):
        names = real(root, report, out)
        (out / "a.md").unlink()
        (out / "extra.md").write_text("x\n")
        (out / "other.md").write_text("y\n")
        return ["extra.md", *names[1:]]  # its own word on what it copied is not trusted, nor what it does not say

    monkeypatch.setattr(release, "export", faulty)
    assert cli.main(["release", "export", "--out", str(tmp_path / "copy")]) == cli.EXIT_QA_FAILED
    said = capsys.readouterr().out
    assert "a.md: a ship rule that matches no file" in said and "a.md: on the list and not in the copy" in said
    for name in ("extra.md", "other.md"):
        assert f"{name}: no rule" in said and f"{name}: in the copy and not on the list" in said
    assert said.endswith("the copy compared with that version and checked again: 6 problems\n")


def test_a_file_that_changes_while_the_copy_is_made_is_found(saved, tmp_path, monkeypatch, capsys):
    """The checkout was clean when the command began; what it copies is compared with git, not with the checkout."""
    real = release.export

    def late(root, report, out):
        (root / "a.md").write_text("a later text\n")
        return real(root, report, out)

    monkeypatch.setattr(release, "export", late)
    assert cli.main(["release", "export", "--out", str(tmp_path / "copy")]) == cli.EXIT_QA_FAILED
    said = capsys.readouterr().out
    assert "a.md: not as git saved it" in said and said.endswith("checked again: 1 problems\n")


@pytest.mark.skipif(not (in_a_checkout() and release.PRICES.is_file()), reason="the typed prices are local data")
def test_this_repository_can_be_exported_without_its_private_files(tmp_path, monkeypatch, capsys):
    """As if what stands in the checkout now were saved."""
    now = {n: release.as_git_saves(Path(n)) for n in release.files(Path("."))}
    monkeypatch.setattr(runrecord, "code_version", lambda: {"state": "clean", "commit": "c" * 40, "dirty_paths": []})
    monkeypatch.setattr(release, "saved_version", lambda root, version: now)
    out = tmp_path / "copy"
    code = cli.main(["release", "export", "--out", str(out)])
    said = capsys.readouterr()
    assert code == 0, said.out + said.err
    left = set(release.files(Path("."))) - set(release.in_folder(out))
    assert left == set(LEFT_OUT) and f"{len(LEFT_OUT)} left out as private" in said.out
    assert os.access(out / "scripts/demo.command", os.X_OK)
