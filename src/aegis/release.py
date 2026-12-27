"""Release screening (M6 increment 1, D-233): every file has one recorded decision, and nothing private ships.

`configs/release.toml` holds the rules. An exact path decides for its file; otherwise exactly one pattern must match
(`*` also crosses folders). The files are those git tracks or would add. A file without a decision, a pattern clash,
a private detail in a file that ships or is held, or a typed closing price in one that ships is a problem. It names
the file, the line and the kind of finding, never the text found. A file that is not text ships only as the exact
bytes that were reviewed, and a link never does. A number that equals a typed close by chance may stay in a file whose
rule says why, again for the exact reviewed bytes only (D-239), and so may a long decimal that looks like a key, when
it fills its field of the CSV column that the rule names (D-241). The check reads only. `export` copies what `shipped`
returns after the final check, which allows no hold and needs the local price input, into a new folder (D-245), and
`differences` compares that folder with what git saved (Codex BBG1; D-247).
"""

from __future__ import annotations

import csv
import hashlib
import math
import os
import re
import subprocess
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

RULES = Path("configs/release.toml")
PRICES = Path("data/local/price_input.csv")
SHIP, HOLD, PRIVATE = "ship", "hold", "private"
DECISIONS = (SHIP, HOLD, PRIVATE)
KEY, CLOSE = "a key or password", "a locally typed closing price"
PRIVATE_DETAILS = {
    "a home or temporary folder": r"/Users/\w|/home/[a-z]\w*/|/private/(?:tmp|var)/"
                                  r"|(?i:\b[a-z]:[\\/]{1,2}users[\\/]{1,2}\w)",
    "an email address": r"[\w.+-]+@(?!example\.)[\w-]+(?:\.[\w-]+)*\.(?!invalid\b)[A-Za-z]{2,}\b",
    "an agent or session id": r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b|\bm-[0-9a-f]{12}\b|\blocal_[0-9a-f]{8}",
    KEY: r"(?i)(?:api[_-]?key|token|secret|passw(?:or)?d)\w*['\"]?\s*[=:]\s*['\"]?[\w+/-]{16,}"
         r"|\bsk-[\w-]{16,}|\bgh[pousr]_\w{20,}|\bgithub_pat_\w{20,}|\bAKIA[0-9A-Z]{16}"
         r"|BEGIN [A-Z ]*PRIVATE KEY"
         r'|(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f]|",\d+,"[a-z-]+")',  # the last: not a fixture's fact id
    "another private project": r"(?i)alphalab[-]corporate",
}  # fmt: skip

FIELD = re.compile(r'("(?:[^"]|"")*"|[^",\n]*)(,|\n|\Z)')  # one field of a CSV text and what ends it


@dataclass(frozen=True)
class Rule:
    path: str
    decision: str
    source: str
    why: str
    sha256: str = ""  # of the reviewed file, for one that is not text or has one of the two entries below
    equal_numbers: str = ""  # why a number in this exact file that equals a typed close is not that close
    long_decimals: str = ""  # the column of this exact CSV file whose long decimals are no keys, as `why` explains


@dataclass
class Report:
    decided: dict[str, Rule] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    prices_checked: bool = False
    final: bool = False

    def counts(self) -> Counter:
        return Counter(rule.decision for rule in self.decided.values())


def read_rules(path: Path = RULES) -> list[Rule]:
    rules = [Rule(**row) for row in tomllib.loads(Path(path).read_text())["file"]]
    for rule in rules:
        if rule.decision not in DECISIONS:
            raise ValueError(f"{path}: {rule.path}: the decision is {rule.decision!r}, not one of {DECISIONS}")
        if not (rule.source.strip() and rule.why.strip()):
            raise ValueError(f"{path}: {rule.path}: a rule needs its source and its reason")
        if (rule.equal_numbers or rule.long_decimals) and not rule.sha256:
            raise ValueError(f"{path}: {rule.path}: such numbers may stay only in the exact file of a SHA-256")
    twice = [p for p, n in Counter(rule.path for rule in rules).items() if n > 1]
    if twice:
        raise ValueError(f"{path}: listed twice: {', '.join(twice)}")
    return rules


def files(root: Path) -> list[str]:
    """Every file the next commit could hold: tracked, or new and not ignored; so a new file is seen before it is in."""
    command = ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    done = subprocess.run(command, cwd=root, capture_output=True, text=True, check=True)
    names = {name for name in done.stdout.split("\0") if name}
    return sorted(n for n in names if (root / n).is_symlink() or (root / n).is_file())


def reviewed_prices(path: Path = RULES) -> str:
    """The SHA-256 of the price input the final check must read, so that no typed price is missing from it."""
    return tomllib.loads(Path(path).read_text())["prices_sha256"]


def typed_closes(path: Path = PRICES, sha256: str = "") -> set[str]:
    """The closes a person typed locally, as text without trailing zeros; empty when there is no local price input."""
    if not Path(path).is_file():
        return set()
    data = Path(path).read_bytes()
    if sha256 and hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(f"{path}: not the price input the rules name")
    closes = [float(row["close"] or "nan") for row in csv.DictReader(data.decode("utf-8").splitlines())]
    if not closes or not all(0 < close < math.inf for close in closes):
        raise ValueError(f"{path}: every row needs a usable close")
    return {f"{close:f}".rstrip("0").rstrip(".") for close in closes}


def _decimals(text: str, column: str) -> list[tuple[int, int]]:
    """From where to where each decimal reaches that fills its field in this column of a CSV text. A comma inside
    quotation marks ends no field (Codex BAX3), and a text that is no plain CSV has no such field."""
    spans, wanted, at, row, col = [], None, 0, 0, 0
    while at < len(text):
        if (cell := FIELD.match(text, at)) is None:
            return []
        if row == 0 and cell[1] == column:
            wanted = col
        elif col == wanted and re.fullmatch(r"-?\d+\.\d+", cell[1]):
            spans.append(cell.span(1))
        at, row, col = cell.end(), row + (cell[2] != ","), col + 1 if cell[2] == "," else 0
    return spans


def _found(text: str, closes: set[str], column: str = "") -> list[tuple[int, str]]:
    """The line and the kind of each finding, never its text. With `column`, what looks like a key is no finding when
    all of it lies inside a decimal that fills its field of that column."""
    patterns, explained = dict(PRIVATE_DETAILS), _decimals(text, column) if column else []
    if closes:
        anyone = "|".join(re.escape(c) + (r"0*" if "." in c else r"(?:\.0+)?") for c in sorted(closes))
        patterns[CLOSE] = rf"(?<![\d.])(?:{anyone})(?!\d|\.\d)"  # a comma can part fields
    return [(text.count("\n", 0, hit.start()) + 1, what)
            for what, pattern in patterns.items() for hit in re.finditer(pattern, text)
            if what != KEY or not any(a <= hit.start() and hit.end() <= b for a, b in explained)]  # fmt: skip


def _text(path: Path) -> str | None:
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return None
    return None if "\0" in text else text


def check(
    root: Path, rules: list[Rule], names: list[str], closes: set[str] = frozenset(), final: bool = False
) -> Report:
    report = Report(prices_checked=bool(closes), final=final)
    exact = {rule.path: rule for rule in rules if "*" not in rule.path}
    patterns = [rule for rule in rules if "*" in rule.path]
    used = set()
    for name in names:
        if (root / name).is_symlink():
            report.problems.append(f"{name}: a link, not a file")
            continue
        found = [exact[name]] if name in exact else [r for r in patterns if fnmatchcase(name, r.path)]
        used |= {rule.path for rule in found}
        if len(found) != 1:
            which = "no rule" if not found else "more than one rule: " + ", ".join(r.path for r in found)
            report.problems.append(f"{name}: {which}")
            continue
        report.decided[name] = found[0]
    report.problems += [f"{r.path}: a ship rule that matches no file" for r in rules
                        if r.decision == SHIP and r.path not in used]  # fmt: skip
    for name, rule in sorted(report.decided.items()):
        if rule.decision == PRIVATE:
            continue
        look_for = closes if rule.decision == SHIP else set()  # a price may be the reason a file is held
        report.problems += [f"{name}: {what} in its name" for _, what in _found(name, look_for)]
        text = _text(root / name)
        reviewed = rule.sha256 == hashlib.sha256((root / name).read_bytes()).hexdigest()
        if text is not None:  # a held file is read too, because a hold ends
            if rule.decision == SHIP and rule.sha256 and not reviewed:
                report.problems.append(f"{name}: not the reviewed file whose SHA-256 its rule gives")
            in_text = set() if rule.equal_numbers and reviewed else look_for
            hits = _found(text, in_text, rule.long_decimals if reviewed else "")
            report.problems += [f"{name}:{line}: {what}" for line, what in hits]
        elif rule.decision == SHIP and not reviewed:
            report.problems.append(f"{name}: not text, so its rule must give the SHA-256 of the reviewed file")
    if final:
        report.problems += [f"{n}: still on hold" for n, r in sorted(report.decided.items()) if r.decision == HOLD]
        if not closes:
            report.problems.append("the final check needs the typed closing prices, and there is no local price input")
    return report


def shipped(report: Report) -> list[str]:
    """The files of the release: only a final check without a problem gives any."""
    if report.problems or not report.final:
        raise ValueError("nothing ships before a final check without a problem")
    return sorted(name for name, rule in report.decided.items() if rule.decision == SHIP)


def export(root: Path, report: Report, out: Path) -> list[str]:
    """Copy the files of the release and nothing else into a new folder outside the checkout: the same bytes, and the
    permission to run a file as a program where it has one."""
    names, out = shipped(report), Path(out)
    if os.path.lexists(out):
        raise ValueError(f"{out} is there already; name a new folder")
    if out.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError(f"{out} is inside the checkout; name a folder outside it")
    for name in names:
        source, target = Path(root) / name, out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        target.chmod(0o755 if source.stat().st_mode & 0o100 else 0o644)
    return names


def _stop(error: OSError) -> None:
    raise error


def in_folder(folder: Path) -> list[str]:
    """Every file or link below a folder, hidden ones too: what a repository made of the folder would hold. A folder
    that cannot be read is an error, because nobody knows what is in it."""
    found = (Path(at) / name for at, below, names in os.walk(folder, onerror=_stop) for name in (*names, *below))
    return sorted(p.relative_to(folder).as_posix() for p in found if p.is_symlink() or not p.is_dir())


def saved_version(root: Path, version: str) -> dict[str, tuple[str, str]]:
    """What git saved for each file of a version: its kind (100755 where it may be run) and its checksum."""
    done = subprocess.run(["git", "ls-tree", "-r", "-z", version], cwd=root, capture_output=True, text=True, check=True)
    lines = (line.partition("\t") for line in done.stdout.split("\0") if line)
    return {name: (what.split()[0], what.split()[2]) for what, _, name in lines}


def as_git_saves(path: Path) -> tuple[str, str]:
    """The kind and the checksum git would give this file; a link differs from every file."""
    if path.is_symlink():
        return "120000", ""
    data = path.read_bytes()
    checksum = hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()
    return "100755" if path.stat().st_mode & 0o100 else "100644", checksum


def differences(folder: Path, names: list[str], version: dict[str, tuple[str, str]]) -> list[str]:
    """Where a copy is not exactly the files on the list as that version holds them. The rules alone cannot tell: a file
    too many or too few can still match a rule that covers a folder."""
    listed, there = set(names), set(in_folder(folder))
    return ([f"{n}: on the list and not in the copy" for n in sorted(listed - there)]
            + [f"{n}: in the copy and not on the list" for n in sorted(there - listed)]
            + [f"{n}: not as git saved it" for n in sorted(listed & there)
               if as_git_saves(folder / n) != version.get(n)])  # fmt: skip
