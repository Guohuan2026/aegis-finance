"""The documents against the code and the data (M6 increment 5; Codex BAZ4; D-242). No command is run here: each command
line is parsed, each link is followed, and each figure and checksum is compared with the file it comes from."""

from __future__ import annotations

import argparse
import csv
import json
import posixpath
import re
import shlex
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from aegis import release, reproduce
from aegis.app import case
from aegis.cli import build_parser
from aegis.export import recalc

# These say how Aegis is today. The others record what was done (decisions, gates, reviews, the roadmap) or are approved
# reports: their command lines were right on their day, so only their links are checked.
GUIDES = ("README.md", "data/public/README.md", "docs/COMMANDS.md", "docs/DATA_SCHEMA.md", "docs/DEMO.md",
          "docs/INSTALL.md", "docs/LIMITATIONS.md", "docs/METHODOLOGY.md", "docs/POWERBI.md",
          "docs/REPRODUCIBILITY.md", "docs/TECHNICAL.md")  # fmt: skip
PROGRAMS = {"aegis", "cd", "git", "python", "python3.12", "ruff", "source", "streamlit", "uv"}
IN_GIT = ("configs/", "data/curated/", "data/public/", "docs/", "scripts/", "src/", "tests/")
FENCE = re.compile(r"^( *)```(\w*)\n(.*?)^\1```$", re.M | re.S)


def read(name: str) -> str:
    return Path(name).read_text()


def flat(name: str) -> str:
    """The text with every line break and run of spaces as one space, so that a sentence is found where it wraps."""
    return " ".join(read(name).split())


def prose(text: str) -> str:
    return FENCE.sub("", text)


def command_lines(text: str) -> list[str]:
    """What the shell blocks of a document tell a reader to type."""
    blocks = [body for _, language, body in FENCE.findall(text) if language == "bash"]
    return [line.strip() for body in blocks for line in body.replace("\\\n", " ").splitlines() if line.strip()]


def below(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    return next((a.choices for a in parser._actions if isinstance(a, argparse._SubParsersAction)), {})


def leaves(parser: argparse.ArgumentParser, path: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    """Every command of the program, as its words."""
    under = below(parser)
    return [leaf for name, sub in under.items() for leaf in leaves(sub, (*path, name))] if under else [path]


def options(parser: argparse.ArgumentParser) -> set[str]:
    """Every option of the program, whatever its command."""
    return {o for a in parser._actions for o in a.option_strings}.union(*map(options, below(parser).values()))


def unknown(words: list[str], parser: argparse.ArgumentParser) -> str:
    """The first word of a mention, such as `aegis value grid --grid wacc-growth`, that the program does not know."""
    while words and (under := below(parser)) and not words[0].startswith(("-", "<")):
        if words[0] not in under:
            return words[0]
        parser, words = under[words[0]], words[1:]
    own = {o for action in parser._actions for o in action.option_strings}
    return next((w for w in words if w.startswith("--") and w.partition("=")[0] not in own), "")


def missing(word: str, root: Path = Path(".")) -> bool:
    """Whether a word is the path of a file that the repository should hold but does not."""
    return word.startswith(IN_GIT) and not re.search(r"[<>*{}\s]|\.\.\.|XX", word) and not (root / word).exists()


# --- commands ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", GUIDES)
def test_every_command_line_of_a_guide_is_accepted(name):
    for line in command_lines(read(name)):
        for part in line.split(" && "):
            words = [w for w in shlex.split(part) if not re.fullmatch(r"[A-Z_]+=\w+", w)]
            assert words[0] in PROGRAMS, line
            assert not [w for w in words if missing(w)], line
            if words[0] == "aegis":
                build_parser().parse_args(words[1:])  # leaves with an error message if the program refuses the line


@pytest.mark.parametrize("name", GUIDES)
def test_every_command_a_guide_mentions_exists(name):
    parser, text = build_parser(), prose(read(name))
    mentions = [m.split() for m in re.findall(r"`aegis (?!`)([^`]+)`", text)]
    assert [(m, word) for m in mentions if (word := unknown(m, parser))] == []
    alone = set(re.findall(r"`(--[\w-]+)[^`]*`", text))
    assert alone <= options(parser) | {"--no-deps", "--only-binary"}  # the last two are the package installer's


def test_the_command_guide_holds_every_command():
    lines = [shlex.split(line)[1:] for line in command_lines(read("docs/COMMANDS.md")) if line.startswith("aegis ")]
    every = leaves(build_parser())
    assert len(every) == len(set(every)) > 60
    assert [" ".join(c) for c in every if not any(tuple(words[: len(c)]) == c for words in lines)] == []


def test_the_checks_see_a_wrong_command_and_a_wrong_path():
    """The checks above find nothing today, so here they must find what is wrong."""
    parser = build_parser()
    assert unknown(["credit", "metric"], parser) == "metric" and unknown(["credits"], parser) == "credits"
    assert unknown(["value", "grid", "--gird", "x"], parser) == "--gird"
    assert unknown(["value", "<command>"], parser) == "" and unknown(["--gird"], parser) == "--gird"
    assert unknown(["build", "--db", "x.duckdb"], parser) == "" and unknown(["credit"], parser) == ""
    assert missing("docs/NO_SUCH.md") and not missing("docs/COMMANDS.md")
    assert not missing("docs/<name>.md") and not missing("outputs/x.csv")
    text = "```bash\naegis a\n```\n\n   ```bash\n   aegis b \\\n     --c\n   ```\n\n```text\naegis d\n```\n"
    assert [line.split() for line in command_lines(text)] == [["aegis", "a"], ["aegis", "b", "--c"]]


# --- links and paths --------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def decided() -> dict[str, str]:
    """The release decision of every file of the repository."""
    root = Path(".")
    report = release.check(root, release.read_rules(), release.files(root))
    return {name: rule.decision for name, rule in report.decided.items()}


def anchors(text: str) -> set[str]:
    """The anchors that GitHub gives a document's headings."""
    seen, out = Counter(), set()
    for heading in re.findall(r"^#{1,6} +(.+?) *$", prose(text), re.M):
        words = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).lower()
        slug = re.sub(r"[^\w\- ]", "", words).replace(" ", "-")
        out.add(f"{slug}-{seen[slug]}" if seen[slug] else slug)
        seen[slug] += 1
    return out


def links(name: str, text: str) -> list[tuple[str, str, str]]:
    """Every link of a document but those to the web: as it is written, the file it leads to, and the heading."""
    out = []
    for target in re.findall(r"\]\(([^)]*)\)", re.sub(r"`[^`\n]*`", "", prose(text))):
        if not re.fullmatch(r"https://[\w.-]+\S*", target):
            path, _, anchor = target.partition("#")
            full = posixpath.normpath(posixpath.join(posixpath.dirname(name), path)) if path else name
            out.append((target, full, anchor))
    return out


def bad_links(name: str, text: str, decided: dict[str, str]) -> list[str]:
    """The links of a document that lead to no file, to a private one, or to a heading that is not there."""
    bad = []
    for target, full, anchor in links(name, text):
        found = {d for n, d in decided.items() if n == full or n.startswith(full + "/")} - {release.PRIVATE}
        if not found or (anchor and anchor not in anchors(text if full == name else read(full))):
            bad.append(target)
    return bad


def test_no_link_of_a_document_that_ships_is_broken_or_leads_to_a_private_file(decided):
    documents = [n for n, decision in decided.items() if n.endswith(".md") and decision != release.PRIVATE]
    assert set(GUIDES) <= set(documents)
    assert {n: bad for n in documents if (bad := bad_links(n, read(n), decided))} == {}


def test_no_file_waits_for_a_decision(decided):
    """Guohuan decided the last open one, the share price (H3, D-245); a release could not be made with a held file."""
    assert release.HOLD not in decided.values()


def test_a_wrong_link_is_found():
    decided = {"README.md": "ship", "docs/A.md": "hold", "docs/B.md": "private", "docs/x/y.png": "ship"}
    text = "# One two\n\n## One, two!\n\n[a](docs/A.md) [b](docs/B.md) [c](docs/C.md) ![d](docs/x/y.png) [e](docs/x/)\n"
    text += "`[f](g)` [h](#one-two-1) [i](#three) [j](https://a.org/b) [k](docs/A.md 'title')\n"
    assert bad_links("README.md", text, decided) == ["docs/B.md", "docs/C.md", "#three", "docs/A.md 'title'"]
    assert bad_links("docs/A.md", "[a](../README.md) [b](x/y.png) [c](../docs/B.md)\n", decided) == ["../docs/B.md"]


def shown_wrong(text: str) -> list[str]:
    """What GitHub does not show as it is written (D-252). A bar ends a table cell, also between backticks, unless a
    backslash stands before it, and a row's cells beyond the head's are dropped. Rows without a head line are no table.
    A word in angle brackets is read as HTML and dropped, and two dollar signs can make a formula of what is between."""
    wrong = []
    for table in re.findall(r"(?:^ *\|.*\n?)+", prose(text), re.M):
        rows = table.splitlines()
        cells = [len(re.split(r"(?<!\\)\|", row.strip())) for row in rows]
        if len(rows) < 2 or not re.fullmatch(r" *\|(?: *:?-+:? *\|)+ *", rows[1]):
            wrong.append(f"no head: {rows[0]}")
        wrong += [f"uneven: {row}" for row, n in zip(rows, cells, strict=True) if n != cells[0]]
    for part in re.split(r"\n\s*\n|\n(?= *(?:[-*+]|\d+\.) )|\n(?= *\|)|\n(?=#)", prose(text)):
        for piece in re.split(r"(?<!\\)\|", re.sub(r"`[^`]*`", "", part)):
            wrong += [f"HTML: {tag}" for tag in re.findall(r"<[A-Za-z/!][^<>]*>", piece)]
            wrong += [f"formula: {found}" for found in re.findall(r"\$(?=[^\s$])[^$]*\$(?![0-9A-Za-z])", piece)]
    return wrong


def test_github_shows_every_document_as_it_is_written(decided):
    documents = [n for n, decision in decided.items() if n.endswith(".md") and decision != release.PRIVATE]
    assert {n: wrong for n in documents if (wrong := shown_wrong(read(n)))} == {}


def test_what_github_shows_wrongly_is_found():
    head = "| a | b |\n|---|---|\n"
    good = f"{head}| `x\\|y` | $5 and $6 |\n\n- `<id>` for $5\n- in $ millions\n\n```text\n| 1 | <id>\n```\n"
    assert shown_wrong(good) == []
    assert shown_wrong(f"{head}| 1 |\n| `x|y` | 2 |\n") == ["uneven: | 1 |", "uneven: | `x|y` | 2 |"]
    assert shown_wrong(f"{head}| 1 | 2 |\n\n| 3 | 4 |\n| 5 | 6 |\n") == ["no head: | 3 | 4 |"]
    assert shown_wrong("run <id>, by unit ($m, $m from $, x)\n") == ["HTML: <id>", "formula: $m from $"]


def unpublished(word: str, decided: dict[str, str]) -> bool:
    """Whether everything at or below a path is private, so that the public copy does not have it (D-245)."""

    def at(name: str) -> bool:
        return name == word or name.startswith(word + "/")

    ships = any(at(name) for name, decision in decided.items() if decision != release.PRIVATE)
    return not ships and any(at(rule.path) for rule in release.read_rules() if rule.decision == release.PRIVATE)


def wrong_paths(text: str, decided: dict[str, str]) -> list[str]:
    """The paths a guide names that are not there, and those the public copy leaves out without the guide saying so."""
    wrong = []
    for part in re.split(r"\n\s*\n|\n(?=\|)", prose(text)):
        for word in (w.rstrip("/") for w in re.findall(r"`([^`\s]+)`", part)):
            left_out = word.startswith(IN_GIT) and unpublished(word, decided)
            if "not in the public copy" not in " ".join(part.split()) if left_out else missing(word):
                wrong.append(word)
    return sorted(wrong)


@pytest.mark.parametrize("name", GUIDES)
def test_every_path_a_guide_names_is_there_or_said_to_be_left_out(name, decided):
    assert wrong_paths(read(name), decided) == []


def test_a_path_that_is_left_out_without_a_word_is_found(decided):
    deck, pack = "docs/deliverables/m5/2026-11-28/presentation", "docs/committee/hsy/2026-11-28"
    assert unpublished(deck, decided) and unpublished(f"{pack}/equity_analyst.md", decided)
    assert not unpublished(pack, decided) and not unpublished("docs/deliverables", decided)
    said = f"The deck, `{deck}/`, is not in the\npublic copy.\n\nThe pack is in `{pack}/`.\n"
    assert wrong_paths(said, decided) == []
    assert wrong_paths(f"The deck is in `{deck}/`.\n\n{said}", decided) == [deck]
    assert wrong_paths(f"| `{deck}` | the deck |\n| x | not in the public copy |\n", decided) == [deck]
    assert wrong_paths("`docs/NO_SUCH.md` is not in the public copy.\n", decided) == ["docs/NO_SUCH.md"]


def test_the_ci_recipe_installs_as_the_guide_says_and_rebuilds_the_case():
    """GitHub's machine follows the guide's own lines (D-245), so a green run also shows that the guide works there."""
    first, second = read(".github/workflows/ci.yml").split("\n  pip:")
    guide, (_, with_pip) = read("docs/INSTALL.md"), read("docs/INSTALL.md").split("## With pip instead of uv")
    steps = [line for line in command_lines(guide.split("## Check that it works")[0]) if line.startswith("uv ")]
    assert len(steps) == 3 and [line for line in steps if first.count(line + "\n") != 1] == []
    steps = command_lines(with_pip.split("\n## ")[0])
    assert len(steps) == 4 and [line for line in steps if line + "\n" not in second] == []
    assert first.count("aegis reproduce\n") == second.count("aegis reproduce\n") == 1
    assert "continue-on-error" not in first + second  # a step that fails makes the run fail, though the next ones run
    assert "python -m pytest -q\n" in first and "ruff check .\n" in first and "ruff format --check .\n" in first
    pinned = re.findall(r"uses: (\S+)@([0-9a-f]{40})  # v", first + second)
    assert len(pinned) == (first + second).count("uses: ") == 4
    assert re.findall(r"runs-on: (\S+)", first + second) == ["ubuntu-24.04"] * 2
    assert "AEGIS_SOFFICE: not-installed" in first  # another version of LibreOffice there would fail the tests (L64)


# --- the README -------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def approved() -> case.Case:
    return case.read(Path("."))


@pytest.fixture(scope="module")
def index() -> dict:
    return json.loads(reproduce.INDEX.read_text())


def table(name: str) -> list[dict[str, str]]:
    with Path(name).open(newline="") as f:
        return list(csv.DictReader(f))


def figures(text: str) -> Counter[str]:
    """How often each amount in dollars, percentage and multiple stands in a text."""
    return Counter(re.findall(r"\$[\d,]*\d(?:\.\d+)?|\d[\d,]*(?:\.\d+)?%|\d[\d,]*\.\d+x", text))


def test_the_figures_of_the_readme_are_the_approved_ones(approved):
    """Each with its unit, its date and its basis, from one entry of the run log; and no other figure stands there."""
    b, d = (approved.results["value bridge"][part] for part in ("bridge", "dcf"))
    gap = approved.results["liquidity quarterly"]["schedule"]["first_gap"]
    ladder = approved.results["credit ladder"]["ladder"]
    metrics = {(m["metric_id"], m["fiscal_year"], m["basis"]): m for m in approved.results["credit metrics"]["metrics"]}
    leverage = metrics["debt_to_ebitda", 2025, "reported history"]
    line = float(ladder["commitment"]) / 1e6
    expected = [
        f"| Value per share | ${b['per_share']:.2f} | modelled, base case, at {d['valuation_date']}, the last balance "
        f"sheet; ${b['per_share_at_cutoff']:.2f} carried forward to {b['cutoff']} |",
        f"| Enterprise value | ${d['enterprise_value']:,.1f} million | modelled, base case, at {d['valuation_date']}; "
        f"{d['terminal_share']:.0%} of it lies beyond FY2030 |",
        f"| Discount rate (WACC) | {d['wacc']:.2%} | modelled, from market rates and cited inputs usable at "
        f"{b['cutoff']} |",
        f"| Long-term growth | {d['growth']:.2%} a year | Claude's judgment, from FY2031 on |",
        f"| Debt / EBITDA | {leverage['value']:.2f}x | calculated from reported FY2025 figures |",
        f"Hershey's bank credit line of ${line:,.1f} million ends on {ladder['expiry']}.",
        f"first shows a gap on it: ${gap['gap']:,.1f} million, and ${gap['shortfall']:,.1f} million would need "
        f"refinancing",
    ]
    assert gap["when"] == ladder["expiry"] and [s for s in expected if s not in flat("README.md")] == []
    assert figures(read("README.md")) == sum(map(figures, expected), Counter())
    said = [f"{d['wacc']:.2%} at {b['cutoff']}", f"The DCF to enterprise value at {d['valuation_date']} (D-095; "
            f"{d['enterprise_value']:,.1f} $m)", f"(${b['per_share']:.2f} a share)"]  # fmt: skip
    assert [s for s in said if s not in flat("docs/COMMANDS.md")] == []


def test_the_example_decision_of_the_readme_cites_its_evidence():
    text = flat("README.md")
    line = [r for r in table("data/curated/debt_instruments.csv") if r["instrument_id"] == "hsy-revolver-2030"]
    agreement, latest = line[0], line[-1]
    assert f"allows two extensions of one year each (SEC filing {agreement['accession']})" in text
    assert "extendable by one year at most twice" in agreement["terms"]
    assert f"still gives the same end date ({latest['accession']})" in text and latest["as_of"] == "2026-09-27"
    assert latest["maturity_date"] == agreement["maturity_date"]
    drivers = tomllib.loads(read("configs/assumptions/hsy_base.toml"))["assumptions"]
    for name in ("revolver_refinance_share", "cp_rollover_after_expiry"):
        assert drivers[name]["values"] == 0.0 and drivers[name]["basis"] == "judgment:Guohuan"
        assert "D-059" in drivers[name]["rationale"]
    said = "a refinancing date to plan for, not a forecast of default"
    assert said in text and said in flat("docs/deliverables/hsy/2026-11-28/credit_memo/credit_memo.md")


def test_the_counts_of_the_readme_are_those_of_the_public_files(index):
    text, results = flat("README.md"), (len(index["forecasts"]), len(index["results"]))
    checked, left = len(index["reports"]), len(index["reports_not_checked"])
    assert f"It says `same` {sum(results)} times, for {results[0]} forecasts and {results[1]} results" in text
    assert f"checks {checked} of {checked + left} reports and committee packs" in text
    assert f"The other {left} rest on a share price" in text
    issuers = table("data/public/powerbi_v2/dim_issuer.csv")
    counted = {r["issuer_key"] for r in issuers if r["final_count"].lower() == "true"}
    open_ = [r for r in table("data/public/powerbi_v2/fact_watch.csv")
             if r["issuer_key"] in counted and r["watch_state"] == "indeterminate"]  # fmt: skip
    assert f"warning signs at {sum(r['admitted'].lower() == 'true' for r in issuers)} other companies" in text
    listed, larger = ([r for r in table(f"data/curated/universe_ranked{v}.csv") if r["position"]] for v in ("", "_v2"))
    first = sum(r["tier"] != "reserve 4" for r in listed)  # judged before the first verdict (D-164), reserve 4 after it
    assert f"failed with {first} companies and again with {len(listed)}." in text
    assert f"passed after the sample grew to {len(larger)}." in text
    assert f"{len(counted)} companies count, and for {len(open_)} of them the monitor cannot say" in text


def test_the_gates_of_the_readme_stand_where_the_record_says():
    gates = dict(re.findall(r"^\| (G\d) \| .+? \| (.+?) \|$", read("README.md"), re.M))
    passed = dict(re.findall(r"^## (G\d) .*?\*\*passed[^*]*\*\* \((\d{4}-\d\d-\d\d)", read("docs/GATES.md"), re.M))
    assert set(gates) == {f"G{n}" for n in range(1, 7)}
    assert {g: re.findall(r"passed (\d{4}-\d\d-\d\d)", state) for g, state in gates.items()} == {
        g: [passed[g]] if g in passed else [] for g in gates}  # fmt: skip
    assert "failed twice" in gates["G4"] and "amended" in gates["G4"]
    assert "G6" not in passed  # one of its criteria is waived: the next test


def test_a_waiver_is_named_and_never_called_a_pass():
    """VALIDATION §1: a waiver records an exception, its reason and its approver, and turns no criterion into a pass.
    Guohuan waived a person's own hand in Excel (E5) for G6 (D-249). The commit that closes the gate may change
    documents only, so this test knows both states: under review, and closed with one waiver."""
    gate = read("docs/GATES.md").split("\n## G6 ")[1].split("\n## ")[0]
    waived = [row for row in re.findall(r"^\| (.+?) \| (.+?) \| (.+) \|$", gate, re.M) if "waived" in row[1]]
    assert [("E5" in what, state.startswith("**Not met; waived by Guohuan**")) for what, state, _ in waived] == [
        (True, True)]  # fmt: skip
    assert all(said in waived[0][2] for said in ("The exception:", "The reason:", "The approver:"))
    heading = gate.splitlines()[0]
    closed = re.search(r"\*\*closed with one waiver\*\* \((\d{4}-\d\d-\d\d)", heading)
    assert (closed is None) == ("**under review**" in heading)
    readme = re.search(r"^\| G6 \| .+? \| (.+?) \|$", read("README.md"), re.M).group(1)
    assert readme.startswith(f"closed {closed.group(1)}" if closed else "open") and "waiver" in readme
    assert "passed" not in heading + readme
    # the other documents that speak of the Excel check name the waiver too
    assert all("D-249" in read(f"docs/{n}.md") for n in ("LIMITATIONS", "REPRODUCIBILITY", "ROADMAP", "VALIDATION"))


def test_the_readme_is_short_and_its_install_lines_are_the_guides():
    assert len(read("README.md").splitlines()) <= 150
    lines, guide = command_lines(read("README.md")), command_lines(read("docs/INSTALL.md"))
    assert len(lines) == 8 and guide[: len(lines)] == lines
    assert [line for line in guide if "<" in line] == []  # a line can be copied as it stands, the address too
    clone = re.fullmatch(r"git clone https://github\.com/[\w-]+/([\w-]+)\.git", lines[0])
    assert clone and lines[1] == f"cd {clone.group(1)}"


# --- the other guides -------------------------------------------------------------------------------------------------


def test_the_reproducibility_report_names_the_approved_checksums(index):
    text = read("docs/REPRODUCIBILITY.md")
    rows = re.findall(r"^\| (.+?) \| .+? \| `(\w+)` \| (run|entry) `(\w+)` \|$", text, re.M)
    assert rows == [(f"forecast {n}", f["checksum"][:12], "run", f["approved_run"][-12:]) for n, f in
                    index["forecasts"].items()] + [(n, r["checksum"][:12], "entry", r["entry"][:12])
                                                   for n, r in index["results"].items()]  # fmt: skip
    assert f"{len(rows)} of {len(rows)} checksums are the same" in flat("docs/REPRODUCIBILITY.md")


def test_the_reproducibility_report_names_every_report_checked_or_not(index):
    text = read("docs/REPRODUCIBILITY.md")
    columns = re.search(r"^\| Checked \| Not checked, and named \|\n\|---\|---\|\n((?:\|.*\n)+)", text, re.M)[1]
    said = [defaultdict(set), defaultdict(set)]
    for line in columns.splitlines():
        for side, cell in zip(said, line.strip("| ").split(" | "), strict=False):
            who, _, what = cell.strip(" |").partition(": ")
            side[who] |= set(what.split(", ")) if what else set()
    names = {"hsy": "Hershey", "aapl": "Apple", "flr": "Fluor", "m5": "the presentation"}
    for side, listed in zip(said, (index["reports"], index["reports_not_checked"]), strict=True):
        found = defaultdict(set)
        for _, kind, who, _, *what in (path.split("/") for path in listed):
            found[names[who]] |= {"committee pack"} if kind == "committee" else {w.replace("_", " ") for w in what}
        found = {who: what - {"presentation"} for who, what in found.items()}
        assert {who: what for who, what in side.items() if who} == found


def test_the_technical_guide_names_every_part_and_the_locked_versions():
    text = read("docs/TECHNICAL.md")
    parts = re.search(r"^## 2\. .*?(?=^## 3\. )", text, re.M | re.S)[0]
    named = [n for cell in re.findall(r"^\| (`.+?) \|", parts, re.M) for n in re.findall(r"`([\w.]+)`", cell)]
    there = [p.name for p in Path("src/aegis").iterdir()
             if (p / "__init__.py").is_file() or (p.suffix == ".py" and p.name != "__init__.py")]  # fmt: skip
    assert sorted(named) == sorted(there)
    locked = dict(re.findall(r"^([\w.-]+)==([\w.]+)", read("requirements-lock.txt"), re.M))
    versions = dict(re.findall(r"^\| `([\w-]+)` \| ([\d.]+) \| ", text, re.M))
    project = tomllib.loads(read("pyproject.toml"))["project"]
    direct = sum(project["optional-dependencies"].values(), project["dependencies"])
    assert versions == {(name := re.match(r"[\w-]+", d)[0]): locked[name] for d in direct}
    assert f"Install the {len(locked)} packages of the lock file" in read("docs/INSTALL.md")
    office = {version for name in GUIDES for version in re.findall(r"LibreOffice (\d+(?:\.\d+){3})", flat(name))}
    assert office == {recalc.PINNED_VERSION}


# --- the limits -------------------------------------------------------------------------------------------------------

LIMIT = re.compile(r"^\| (L\d+) \| (.+?) \| (.+?) \|$", re.M)


def test_every_limit_keeps_its_number_and_says_what_it_means():
    text = read("docs/LIMITATIONS.md")
    limits = LIMIT.findall(text)
    assert len(limits) == len(re.findall(r"^\| L", text, re.M))
    assert sorted(int(i[1:]) for i, _, _ in limits) == list(range(1, len(limits) + 1))
    for section in text.split("\n## "):
        numbers = [int(i[1:]) for i, _, _ in LIMIT.findall(section)]
        assert numbers == sorted(numbers)
    assert [i for i, _, effect in limits if len(effect.split()) < 2 or re.match(r"Open\b|D-\d+", effect)] == []
    closed = [i for i, limit, _ in limits if re.match(r"Closed \d{4}-\d\d-\d\d \(D-\d+", limit)]
    assert closed == [i for i, limit, _ in limits if re.match(r"(?i)closed|resolved", limit)]
    assert f"{len(closed)} of {len(limits)} are closed" in " ".join(text.split())


def test_the_ten_limits_on_top_are_open_ones_of_the_list():
    text = read("docs/LIMITATIONS.md")
    top = re.search(r"^## The ten that matter most\n(.*?)^## ", text, re.M | re.S)[1]
    items = re.split(r"^\d+\. ", top, flags=re.M)[1:]
    limits = {i: limit for i, limit, _ in LIMIT.findall(text)}
    cited = [re.findall(r"L\d+", item) for item in items]
    assert len(items) == 10 and all(cited)
    assert [i for ids in cited for i in ids if i not in limits or limits[i].startswith("Closed")] == []


def test_the_effects_that_name_a_value_per_share_hold(approved):
    effects = {i: effect for i, _, effect in LIMIT.findall(read("docs/LIMITATIONS.md"))}
    grid, bridge = approved.results["value grid wacc-growth"]["grid"], approved.results["value bridge"]["bridge"]
    at = [[cell["value"] for cell in row] for row in grid["cells"]]
    assert [round(x - grid["rows"][2], 4) for x in grid["rows"]] == [-0.01, -0.005, 0.0, 0.005, 0.01]
    assert [round(x - grid["cols"][2], 4) for x in grid["cols"]] == [-0.01, -0.005, 0.0, 0.005, 0.01]
    share = f"${at[2][2]:.2f}"
    assert f"{grid['rows'][2]:.2%}, is an estimate" in effects["L94"]
    rate, growth = (f"${a:.2f} or ${b:.2f} a share, against {share}" for a, b in
                    ((at[3][2], at[1][2]), (at[2][3], at[2][1])))  # fmt: skip
    assert f"Half a point more or less gives {rate}" in effects["L94"]
    assert f"long-term growth alone gives {growth}" in effects["L96"]
    cost = -bridge["other_nonoperating"] * 1e6 / bridge["shares"]
    assert f"takes ${cost:.2f} off each share" in effects["L97"]
