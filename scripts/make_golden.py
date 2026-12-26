"""Write a golden file from a printed 10-K, using only its human-readable statements (D-021).

Usage: python -I scripts/make_golden.py <10-K.htm> <out.csv>

Rows come from `extract_statements.py`; `tests/golden/label_map.csv` maps each printed caption to a
standardized line item and the sign that converts the printed amount to the standardized convention
(line item "-" marks a caption reviewed and deliberately not standardized). The map is keyed by
printed captions, never by XBRL concepts, so the golden file stays independent of the concept map.
The script stops if any printed row is unmapped, or if a statement's column header is not a run of
consecutive fiscal years (or two balance-sheet dates) in thousands.
"""

from __future__ import annotations

import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from extract_statements import statements

ROOT = Path(__file__).resolve().parents[1]
LABEL_MAP = ROOT / "tests/golden/label_map.csv"
HEADER = re.compile(r"^(For the years ended December 31,|December 31,)$")
SHARE_COUNTS = re.compile(r"^(.*?(?:shares issued|shares, at cost)):.*$")  # equity captions restate counts yearly
COLUMNS = {"IS": 3, "BS": 2, "CF": 3}


def label_map(path: Path = LABEL_MAP) -> dict[tuple[str, str], tuple[str, int]]:
    with open(path, newline="") as fh:
        return {(r["statement"], r["label"]): (r["line_item"], int(r["sign"])) for r in csv.DictReader(fh)}


def golden_rows(document: Path) -> tuple[list[tuple], list[tuple]]:
    mapping = label_map()
    rows, unmapped = [], []
    for code, statement in statements(document).items():
        if "(in thousands" not in statement["title"]:
            raise ValueError(f"{code}: unit not stated as thousands in {statement['title']!r}")
        years = None
        for printed, values in statement["rows"]:
            label = SHARE_COUNTS.sub(r"\1", printed)
            if years is None and HEADER.match(label):
                years = values
                if years != list(range(years[0], years[0] - COLUMNS[code], -1)):
                    raise ValueError(f"{code}: unexpected column header {years}")
                continue
            if years is None:
                raise ValueError(f"{code}: no column header before {label!r}")
            if (code, label) not in mapping:
                unmapped.append((code, label, values))
                continue
            line_item, sign = mapping[(code, label)]
            if line_item == "-":
                continue
            if len(values) != len(years):
                raise ValueError(f"{code} {label!r}: {len(values)} values for {len(years)} columns")
            rows += [(code, line_item, year, sign * value, printed) for year, value in zip(years, values, strict=True)]
    return rows, unmapped


def main(document: Path, out: Path) -> None:
    rows, unmapped = golden_rows(document)
    if unmapped:
        for code, label, values in unmapped:
            print(f"unmapped {code}: {label!r} {values}")
        sys.exit(f"{len(unmapped)} printed rows are not in {LABEL_MAP.name}; review and map them")
    with open(out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["statement", "line_item", "fiscal_year", "value_thousands", "label"])
        writer.writerows(rows)
    print(f"{out}: {len(rows)} values")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
