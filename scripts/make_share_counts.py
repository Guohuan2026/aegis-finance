"""Write data/curated/share_counts.csv from the printed balance-sheet captions of each 10-K (D-026).

Usage: python -I scripts/make_share_counts.py <10-K.htm> [<10-K.htm> ...]

The equity captions print exact share counts per class, for example
"Common stock, shares issued: 163,439,248 in 2022 and 160,939,248 in 2021" or
"Treasury—common stock shares, at cost: 18,713,369 in 2025 and 19,169,956 in 2024".
Each filing contributes its current-year counts; the oldest filing also contributes its comparative
year. Every other comparative must equal the count the prior filing printed for that year, or the
script stops. Like the golden files, this reads only the human-readable statements (D-021).
"""

from __future__ import annotations

import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from extract_statements import statements

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/curated/share_counts.csv"
CIK = 47111
AUTHOR = "Claude Code (scripts/make_share_counts.py)"
CAPTIONS = {  # printed caption prefix -> (share_class, kind)
    "Common stock, shares issued": ("common", "issued"),
    "Class B common stock, shares issued": ("class_b", "issued"),
    "Treasury—common stock shares, at cost": ("common", "treasury"),
}
COUNT = r"(\d{1,3}(?:,\d{3})*)"
TWO_COUNTS = re.compile(rf"^{COUNT} in (\d{{4}}) and {COUNT} in (\d{{4}})$")
ONE_COUNT = re.compile(rf"^{COUNT} in (\d{{4}}) and (\d{{4}})$")
COLUMNS = ("cik", "as_of", "accession", "share_class", "kind", "shares", "citation", "author", "approved_by")


def _counts(text: str) -> dict[int, int]:
    """{year: shares} from the part of a caption after the colon."""
    if m := TWO_COUNTS.match(text):
        return {int(m[2]): int(m[1].replace(",", "")), int(m[4]): int(m[3].replace(",", ""))}
    if m := ONE_COUNT.match(text):
        shares = int(m[1].replace(",", ""))
        return {int(m[2]): shares, int(m[3]): shares}
    raise ValueError(f"unrecognized share-count wording: {text!r}")


def filing_counts(document: Path) -> tuple[str, dict[tuple[str, str], dict[int, int]], dict[tuple[str, str], str]]:
    """(accession, {(class, kind): {year: shares}}, {(class, kind): printed caption}) for one 10-K."""
    accession = re.search(r"__(\d{18})__", document.name)[1]
    accession = f"{accession[:10]}-{accession[10:12]}-{accession[12:]}"
    counts, captions = {}, {}
    for printed, _ in statements(document)["BS"]["rows"]:
        prefix, _, rest = printed.partition(": ")
        if prefix in CAPTIONS:
            counts[CAPTIONS[prefix]] = _counts(rest)
            captions[CAPTIONS[prefix]] = printed
    if set(counts) != set(CAPTIONS.values()):
        raise ValueError(f"{document.name}: found {sorted(counts)}, expected every caption in CAPTIONS")
    return accession, counts, captions


def rows(documents: list[Path]) -> list[list]:
    parsed = sorted((filing_counts(d) for d in documents), key=lambda f: max(next(iter(f[1].values()))))
    out, printed_before = [], {}
    for n, (accession, counts, captions) in enumerate(parsed):
        for key, by_year in counts.items():
            current, comparative = max(by_year), min(by_year)
            if current - comparative != 1:
                raise ValueError(f"{accession} {key}: years {sorted(by_year)} are not consecutive")
            if n and printed_before.get((key, comparative)) != by_year[comparative]:
                raise ValueError(f"{accession} {key}: {comparative} comparative {by_year[comparative]:,} differs from "
                                 f"the prior filing's {printed_before.get((key, comparative))}")  # fmt: skip
            years = [comparative, current] if n == 0 else [current]
            for year in years:
                printed_before[(key, year)] = by_year[year]
                citation = f"10-K {accession}, Consolidated Balance Sheets, caption: {captions[key]}"
                out.append([CIK, f"{year}-12-31", accession, *key, by_year[year], citation, AUTHOR, ""])
    return sorted(out, key=lambda r: (r[1], r[3], r[4]))


def approvals(path: Path) -> dict[tuple[str, ...], str]:
    """approved_by of each row in `path`, keyed by all its other columns (H9).

    A regenerated row keeps its approval only if nothing else in it changed; a changed row needs a new review.
    """
    if not path.exists():
        return {}
    with open(path, newline="") as fh:
        return {tuple(r[c] for c in COLUMNS[:-1]): r["approved_by"] for r in csv.DictReader(fh)}


def main(documents: list[Path], out: Path = OUT, keep_approvals_from: Path = OUT) -> None:
    kept = approvals(keep_approvals_from)
    table = [[*r[:-1], kept.get(tuple(str(v) for v in r[:-1]), "")] for r in rows(documents)]
    with open(out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(COLUMNS)
        writer.writerows(table)
    print(f"{out}: {len(table)} rows")


if __name__ == "__main__":
    main([Path(p) for p in sys.argv[1:]])
