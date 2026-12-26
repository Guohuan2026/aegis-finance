"""One filing's XBRL read offline through Arelle into plain records (D-125).

The filing folder holds the filer's own files (inline or plain instance, schema, linkbases). Arelle resolves the
taxonomies they import from the hash-verified snapshot only: it never goes online. A load that reports a missing
file or a broken schema, linkbase or instance is refused rather than read in part. Facts whose value Arelle could
not convert (an unrecognized inline transformation, a nil) carry no value: they are never read as zero.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from aegis.xbrl import taxonomy

SUMMATION = ("http://www.xbrl.org/2003/arcrole/summation-item", "https://xbrl.org/2023/arcrole/summation-item")
PARENT_CHILD = "http://www.xbrl.org/2003/arcrole/parent-child"
DIMENSION_DOMAIN = "http://xbrl.org/int/dim/arcrole/dimension-domain"
DOMAIN_MEMBER = "http://xbrl.org/int/dim/arcrole/domain-member"
# Arelle message codes that mean the filing was not read whole
REFUSE_PREFIXES = ("IOerror", "xmlSchema", "lxml", "xbrl.3", "xbrl.4", "xbrl.5", "arelle:fileNotFound")


class FilingRefused(RuntimeError):
    """The filing could not be read whole and offline; nothing was extracted."""


@dataclass(frozen=True)
class Fact:
    concept: str  # prefix:local as the concept's schema declares it (the same naming as the calculation arcs)
    value: Decimal | None  # None when nil or not convertible: never zero
    decimals: int | None  # None means INF (exact)
    start: date | None  # None for an instant
    end: date  # the instant, or the last day of the duration
    unit: str
    dims: tuple[tuple[str, str], ...] = ()  # (axis, member), sorted
    nil: bool = False  # tagged xsi:nil (value is then None)
    table: str | None = None  # inline XBRL: the document path of the HTML table holding the fact
    shown: str | None = None  # inline XBRL: the text the reader sees for the fact
    entity: str = ""  # the context's entity identifier (the filer's CIK for its own facts)
    caption: str | None = None  # inline XBRL: the first cell of the fact's table row, as printed

    @property
    def period(self) -> tuple[date | None, date]:
        return (self.start, self.end)


@dataclass(frozen=True)
class Role:
    uri: str
    definition: str
    own: bool  # defined in a schema inside the filing folder (not a standard taxonomy role)


@dataclass(frozen=True)
class Message:
    level: str
    code: str
    text: str


@dataclass
class Filing:
    folder: Path
    entry: str
    facts: list[Fact]  # in the order of the document (D-238)
    roles: list[Role]
    calculation: dict[str, list[tuple[str, str, Decimal]]]  # role -> (parent, child, weight) in arc order
    domains: dict[str, list[tuple[str, str, str]]]  # role -> (arcrole, from, to): dimension-domain, domain-member
    messages: list[Message] = field(default_factory=list)
    presentation: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # role -> (parent, child) in order


def entry_file(folder: Path) -> Path:
    """The instance to load: an inline document (.htm with ix markup) if present, else a plain .xml instance."""
    for p in sorted(folder.glob("*.htm")) + sorted(folder.glob("*.xhtml")):
        if b"http://www.xbrl.org/2013/inlineXBRL" in p.read_bytes()[:200_000]:
            return p
    for p in sorted(folder.glob("*.xml")):
        if (
            b"http://www.xbrl.org/2003/instance" in p.read_bytes()[:4000]
            and b"<link:linkbase" not in p.read_bytes()[:4000]
        ):
            return p
    raise FilingRefused(f"{folder}: no inline or plain XBRL instance found")


def _day(dt, exclusive_end: bool) -> date:
    from arelle.ModelValue import dateunionDate

    return dateunionDate(dt, subtractOneDay=exclusive_end)


def _decimals(raw: str | None) -> int | None:
    if raw in (None, "", "INF"):
        return None
    return int(raw)


def _arcs(model, arcroles: Iterable[str]) -> dict[str, list[tuple[str, str, object]]]:
    out: dict[str, list[tuple[str, str, object]]] = {}
    for arcrole in arcroles:
        rels = model.relationshipSet(arcrole)
        for elr in sorted(rels.linkRoleUris):
            for r in model.relationshipSet(arcrole, elr).modelRelationships:
                out.setdefault(elr, []).append((arcrole, r))
    return out


def arelle_load(entry: Path, cache: Path):
    """Load `entry` offline against `cache`; returns (model or None, messages, close). The caller must call close."""
    from arelle import Cntlr

    messages: list[Message] = []

    class _Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            messages.append(Message(record.levelname, str(getattr(record, "messageCode", "") or ""),
                                    record.getMessage()[:300]))  # fmt: skip

    cntlr = Cntlr.Cntlr(logFileName="logToBuffer", disable_persistent_config=True)
    handler = _Collect()
    cntlr.logger.addHandler(handler)
    cntlr.webCache.workOffline = True
    cntlr.webCache.cacheDir = str(cache.resolve())
    model = cntlr.modelManager.load(str(entry))

    def close() -> None:
        if model is not None:
            model.close()
        cntlr.logger.removeHandler(handler)
        cntlr.close()

    return model, messages, close


def load(folder: Path, cache: Path = taxonomy.CACHE, manifest: Path = taxonomy.MANIFEST) -> Filing:
    """Read the filing in `folder` offline; refuse on any taxonomy snapshot problem or incomplete load."""
    problems = taxonomy.verify(cache, manifest)
    if problems:
        shown = "; ".join(f"{p.kind} {p.path}" for p in problems[:5])
        raise FilingRefused(f"taxonomy snapshot does not match its manifest ({len(problems)} problems: {shown})")
    entry = entry_file(folder)
    model, messages, close = arelle_load(entry, cache)
    try:
        refused = [m for m in messages if m.code.startswith(REFUSE_PREFIXES)]
        if model is None or refused or not getattr(model, "factsInInstance", None):
            why = "; ".join(f"[{m.code}] {m.text[:160]}" for m in refused[:3]) or "no facts loaded"
            raise FilingRefused(f"{entry.name}: not read whole offline ({len(refused)} load errors): {why}")
        return _extract(model, folder.resolve(), entry.name, messages)
    finally:
        close()


def load_zip(path: Path, cache: Path = taxonomy.CACHE, manifest: Path = taxonomy.MANIFEST) -> Filing:
    """Read a filing's XBRL zip from a raw snapshot (verified, extracted to a temporary folder, then removed)."""
    from aegis.xbrl import archive

    try:
        with archive.extracted(path) as folder:
            filing = load(folder, cache, manifest)
    except archive.ArchiveRefused as exc:
        raise FilingRefused(str(exc)) from exc
    filing.folder = path
    return filing


def _inline(fact) -> tuple[str | None, str | None]:
    """For an inline XBRL fact: (the enclosing HTML table's document path, the displayed text); else (None, None)."""
    if type(fact).__name__ != "ModelInlineFact":
        return None, None
    table = next((a for a in fact.iterancestors() if str(a.tag).endswith("}table")), None)
    path = table.getroottree().getpath(table) if table is not None else None
    return path, " ".join("".join(fact.itertext()).split())


def _caption(fact) -> str | None:
    """For an inline XBRL fact in a table: the text of the first cell of its row (the printed caption); else None."""
    if type(fact).__name__ != "ModelInlineFact":
        return None
    row = next((a for a in fact.iterancestors() if str(a.tag).endswith("}tr")), None)
    if row is None:
        return None
    for cell in row:
        if str(cell.tag).endswith(("}td", "}th")):
            text = " ".join("".join(cell.itertext()).split())
            if text:
                return text
    return None


def _extract(model, folder: Path, entry: str, messages: list[Message]) -> Filing:
    facts = []
    # Arelle keeps the facts in a set, whose order changes from run to run; their index is their place in the document
    for f in sorted(model.factsInInstance, key=lambda f: f.objectIndex):
        concept = f.concept
        if concept is None or not concept.isNumeric or f.context is None or f.context.isForeverPeriod:
            continue
        ctx = f.context
        if ctx.isInstantPeriod:
            start, end = None, _day(ctx.instantDatetime, True)
        else:
            start, end = _day(ctx.startDatetime, False), _day(ctx.endDatetime, True)
        value = None if f.isNil or not isinstance(f.xValue, Decimal | int) else Decimal(f.xValue)
        unit = "*".join(sorted(str(m) for m in f.unit.measures[0])) if f.unit is not None else ""
        if f.unit is not None and f.unit.measures[1]:
            unit += "/" + "*".join(sorted(str(m) for m in f.unit.measures[1]))
        dims = tuple(sorted((str(k), str(v.memberQname)) for k, v in ctx.qnameDims.items() if v.isExplicit))
        if any(not v.isExplicit for v in ctx.qnameDims.values()):
            dims += (("typed", "typed"),)
        table, shown = _inline(f)
        entity = str(ctx.entityIdentifier[1]) if ctx.entityIdentifier else ""
        facts.append(Fact(str(concept.qname), value, _decimals(f.decimals), start, end, unit, dims, bool(f.isNil),
                          table, shown, entity, _caption(f)))  # fmt: skip
    roles = []
    for uri, types in model.roleTypes.items():
        for rt in types:
            path = Path(rt.modelDocument.filepath).resolve() if rt.modelDocument.filepath else None
            own = path is not None and folder in path.parents
            roles.append(Role(uri, (rt.definition or "").strip(), own))
    calculation = {elr: [(str(r.fromModelObject.qname), str(r.toModelObject.qname), Decimal(r.weightDecimal))
                         for _, r in arcs] for elr, arcs in _arcs(model, SUMMATION).items()}  # fmt: skip
    domains = {elr: [(a, str(r.fromModelObject.qname), str(r.toModelObject.qname)) for a, r in arcs]
               for elr, arcs in _arcs(model, (DIMENSION_DOMAIN, DOMAIN_MEMBER)).items()}  # fmt: skip
    presentation = {elr: [(str(r.fromModelObject.qname), str(r.toModelObject.qname)) for _, r in arcs]
                    for elr, arcs in _arcs(model, (PARENT_CHILD,)).items()}  # fmt: skip
    return Filing(folder, entry, facts, sorted(set(roles), key=lambda r: (r.uri, r.definition)), calculation,
                  domains, [m for m in messages if m.level in ("ERROR", "CRITICAL", "WARNING")],
                  presentation)  # fmt: skip
