"""Extract the face financial statements from a printed 10-K (HTML), for golden files.

Usage: python -I scripts/extract_statements.py <10-K.htm> [IS|BS|CF]

Independent of the XBRL concept map (D-021): it reads the human-readable tables only. A statement
is the first table after its printed title (for example "CONSOLIDATED STATEMENTS OF INCOME") whose
rows carry amounts. Each row becomes (label, values): "$" and thousands separators are dropped,
parentheses mean negative and a dash means zero. Labels repeated within a statement are numbered
in order ("Other, net#2"). The column header (years or dates) is returned as printed.
SEC EDGAR documents are public filings.
"""

from __future__ import annotations

import html
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

TITLES = {
    "IS": "CONSOLIDATED STATEMENTS OF INCOME",
    "BS": "CONSOLIDATED BALANCE SHEETS",
    "CF": "CONSOLIDATED STATEMENTS OF CASH FLOWS",
}
NUMBER = re.compile(r"^\(?-?\$?\s*\(?[\d,]+(\.\d+)?\)?$")
DASHES = {"\u2014", "\u2013", "-", "$\u2014"}  # em dash, en dash, hyphen: printed zero


class _Tables(HTMLParser):
    """Collects text outside tables (for titles) and tables as rows of cell texts, in document order."""

    def __init__(self) -> None:
        super().__init__()
        self.items: list[tuple[str, object]] = []  # ("text", str) | ("table", rows)
        self.depth, self.rows, self.row, self.cell, self.text = 0, [], None, None, []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if self.depth == 0:
                self._flush_text()
                self.rows = []
            self.depth += 1
        elif tag == "tr" and self.depth:
            self.row = []
        elif tag in ("td", "th") and self.depth:
            self.cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append(_clean("".join(self.cell)))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if any(self.row):
                self.rows.append(self.row)
            self.row = None
        elif tag == "table" and self.depth:
            self.depth -= 1
            if self.depth == 0:
                self.items.append(("table", self.rows))

    def handle_data(self, data):
        if self.depth and self.cell is not None:
            self.cell.append(data)
        elif not self.depth:
            self.text.append(data)

    def _flush_text(self):
        text = _clean(" ".join(self.text))
        if text:
            self.items.append(("text", text))
        self.text = []


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(text).replace("\xa0", " ")).strip()


def _number(cells: list[str]) -> list[int]:
    """Amounts in a row. Cells such as '$', '(1,234', ')' are joined first, as the filer splits them."""
    joined = re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", " ".join(c for c in cells if c)))
    out = []
    for token in joined.replace("$ ", "$").split():
        token = token.strip()
        if token in DASHES or token in ("$—", "—)"):
            out.append(0)
        elif NUMBER.match(token):
            value = int(re.sub(r"[^\d]", "", token.split(".")[0]))
            out.append(-value if token.startswith("(") or token.startswith("-") else value)
    return out


def statements(path: str | Path) -> dict[str, dict]:
    """{statement: {"header": [...], "rows": [(label, [values])]}} for IS, BS and CF."""
    parser = _Tables()
    parser.feed(Path(path).read_text(errors="replace"))
    parser._flush_text()
    out = {}
    for code, title in TITLES.items():
        seen_title = False
        for kind, item in parser.items:
            if kind == "text" and title in item.upper():
                seen_title, title_text = True, item
            elif kind == "table" and seen_title:
                rows, header, seen = [], [], {}
                for cells in item:
                    label = next((c for c in cells if c), "")
                    values = _number(cells[cells.index(label) + 1 :]) if label else []
                    if re.fullmatch(r"(\d{4}\s*)+", " ".join(c for c in cells if c)):
                        header = [c for c in cells if c]
                        continue
                    if not values:
                        continue
                    seen[label] = seen.get(label, 0) + 1
                    rows.append((label if seen[label] == 1 else f"{label}#{seen[label]}", values))
                if len(rows) >= 10:
                    out[code] = {"title": title_text[-120:], "header": header, "rows": rows}
                    break
                seen_title = False
    return out


if __name__ == "__main__":
    wanted = sys.argv[2:] or list(TITLES)
    for code, statement in statements(sys.argv[1]).items():
        if code in wanted:
            print(f"== {code} {statement['title']!r}")
            for label, values in statement["rows"]:
                print(f"{label} | {values}")
