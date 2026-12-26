# ruff: noqa: E501  (long XML literals in a test helper)
"""Tiny synthetic XBRL filings for the footing tests: local schemas and linkbases, no network, no taxonomy."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from aegis.xbrl import taxonomy

NS = {"us-gaap": "http://example.com/us-gaap-test", "dei": "http://example.com/dei-test"}
XL = 'xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink"'
INSTANT = {"Assets", "Cash", "CommonStockValue", "Liabilities", "StockholdersEquity", "CommonStockSharesIssued",
           "EntityCommonStockSharesOutstanding"}  # fmt: skip
SHARES = {"EntityCommonStockSharesOutstanding", "CommonStockSharesIssued"}
ABSTRACT = {"StatementClassOfStockAxis", "ClassOfStockDomain", "CommonClassAMember", "CommonClassBMember"}


@dataclass
class Spec:
    """A filing: roles (id -> title), calc arcs per role (parent, child, weight), facts, member listing."""

    roles: dict[str, str] = field(default_factory=lambda: {
        "BS": "0000002 - Statement - Consolidated Balance Sheets",
        "IS": "0000003 - Statement - Consolidated Statements of Income",
        "CF": "0000004 - Statement - Consolidated Statements of Cash Flows",
    })  # fmt: skip
    calc: dict[str, list[tuple[str, str, int]]] = field(default_factory=lambda: {
        "BS": [("Assets", "Cash", 1), ("Assets", "CommonStockValue", 1)],
        "IS": [("NetIncomeLoss", "Revenues", 1), ("NetIncomeLoss", "CostOfRevenue", -1)],
        "CF": [("NetCashProvidedByUsedInOperatingActivities", "NetIncomeLoss", 1),
               ("NetCashProvidedByUsedInOperatingActivities", "OtherNoncashIncomeExpense", 1)],
    })  # fmt: skip
    # (concept, period "2025-12-31" or "2025-01-01/2025-12-31", value or None for nil, decimals, member or "")
    facts: list[tuple[str, str, str | None, str, str]] = field(default_factory=lambda: [
        ("us-gaap:Assets", "2025-12-31", "1000000", "-3", ""),
        ("us-gaap:Cash", "2025-12-31", "700000", "-3", ""),
        ("us-gaap:CommonStockValue", "2025-12-31", "200000", "-3", "CommonClassAMember"),
        ("us-gaap:CommonStockValue", "2025-12-31", "100000", "-3", "CommonClassBMember"),
        ("us-gaap:CommonStockSharesIssued", "2025-12-31", "60", "INF", "CommonClassAMember"),
        ("us-gaap:CommonStockSharesIssued", "2025-12-31", "15", "INF", "CommonClassBMember"),
        ("us-gaap:CommonStockSharesIssued", "2025-12-31", "75", "INF", ""),
        ("dei:EntityCommonStockSharesOutstanding", "2026-01-31", "50", "INF", "CommonClassAMember"),
        ("dei:EntityCommonStockSharesOutstanding", "2026-01-31", "10", "INF", "CommonClassBMember"),
        ("us-gaap:Revenues", "2025-01-01/2025-12-31", "900000", "-3", ""),
        ("us-gaap:CostOfRevenue", "2025-01-01/2025-12-31", "600000", "-3", ""),
        ("us-gaap:NetIncomeLoss", "2025-01-01/2025-12-31", "300000", "-3", ""),
        ("us-gaap:OtherNoncashIncomeExpense", "2025-01-01/2025-12-31", "50000", "-3", ""),
        ("us-gaap:NetCashProvidedByUsedInOperatingActivities", "2025-01-01/2025-12-31", "350000", "-3", ""),
    ])  # fmt: skip
    members: dict[str, list[str]] = field(default_factory=lambda: {"BS": ["CommonClassAMember", "CommonClassBMember"]})
    nested: bool = False  # nest the second member under the first
    extra_import: str = ""  # a schemaLocation the loader cannot resolve offline


def _concepts(spec: Spec) -> dict[str, set[str]]:
    names: dict[str, set[str]] = {"us-gaap": set(ABSTRACT), "dei": set()}
    for arcs in spec.calc.values():
        for p, c, _ in arcs:
            names["us-gaap"].update((p, c))
    for concept, *_ in spec.facts:
        prefix, local = concept.split(":")
        names[prefix].add(local)
    return names


def _element(name: str) -> str:
    if name in ABSTRACT:
        group = "xbrldt:dimensionItem" if name.endswith("Axis") else "xbrli:item"
        return (f'<xs:element id="e_{name}" name="{name}" type="xbrli:stringItemType" substitutionGroup="{group}" '
                f'abstract="true" xbrli:periodType="duration" nillable="true"/>')  # fmt: skip
    kind = "xbrli:sharesItemType" if name in SHARES else "xbrli:monetaryItemType"
    period = "instant" if name in INSTANT else "duration"
    return (f'<xs:element id="e_{name}" name="{name}" type="{kind}" substitutionGroup="xbrli:item" '
            f'xbrli:periodType="{period}" nillable="true"/>')  # fmt: skip


def write(folder: Path, spec: Spec | None = None) -> Path:
    spec = spec or Spec()
    folder.mkdir(parents=True, exist_ok=True)
    names = _concepts(spec)
    imports = ('<xs:import namespace="http://www.xbrl.org/2003/instance" '
               'schemaLocation="http://www.xbrl.org/2003/xbrl-instance-2003-12-31.xsd"/>'
               '<xs:import namespace="http://xbrl.org/2005/xbrldt" '
               'schemaLocation="http://www.xbrl.org/2005/xbrldt-2005.xsd"/>')  # fmt: skip
    if spec.extra_import:
        imports += f'<xs:import namespace="http://example.com/missing" schemaLocation="{spec.extra_import}"/>'
    head = ('<?xml version="1.0" encoding="UTF-8"?>\n<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" '
            'xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldt="http://xbrl.org/2005/xbrldt" '
            f'{XL} ')  # fmt: skip
    dei = (f'{head}xmlns:dei="{NS["dei"]}" targetNamespace="{NS["dei"]}" elementFormDefault="qualified">{imports}'
           + "".join(_element(n) for n in sorted(names["dei"])) + "</xs:schema>")  # fmt: skip
    (folder / "dei.xsd").write_text(dei)
    roletypes = "".join(
        f'<link:roleType roleURI="http://example.com/role/{rid}" id="{rid}"><link:definition>{title}</link:definition>'
        "<link:usedOn>link:calculationLink</link:usedOn><link:usedOn>link:definitionLink</link:usedOn></link:roleType>"
        for rid, title in spec.roles.items()
    )
    refs = "".join(
        f'<link:linkbaseRef xlink:type="simple" xlink:href="fx_{k}.xml" '
        f'xlink:role="http://www.xbrl.org/2003/role/{k}LinkbaseRef" '
        'xlink:arcrole="http://www.w3.org/1999/xlink/properties/linkbase"/>'
        for k in ("calculation", "definition")
    )
    gaap = (f'{head}xmlns:us-gaap="{NS["us-gaap"]}" targetNamespace="{NS["us-gaap"]}" elementFormDefault="qualified">'
            f"<xs:annotation><xs:appinfo>{refs}{roletypes}</xs:appinfo></xs:annotation>{imports}"
            + "".join(_element(n) for n in sorted(names["us-gaap"])) + "</xs:schema>")  # fmt: skip
    (folder / "fx.xsd").write_text(gaap)
    roleref = "".join(f'<link:roleRef roleURI="http://example.com/role/{r}" xlink:type="simple" xlink:href="fx.xsd#{r}"/>'
                      for r in spec.roles)  # fmt: skip
    links = []
    for rid, arcs in spec.calc.items():
        locs = sorted({n for p, c, _ in arcs for n in (p, c)})
        body = "".join(f'<link:loc xlink:type="locator" xlink:href="fx.xsd#e_{n}" xlink:label="{n}"/>' for n in locs)
        body += "".join(f'<link:calculationArc xlink:type="arc" xlink:arcrole="http://www.xbrl.org/2003/arcrole/'
                        f'summation-item" xlink:from="{p}" xlink:to="{c}" weight="{w}" order="{i}"/>'
                        for i, (p, c, w) in enumerate(arcs, 1))  # fmt: skip
        links.append(f'<link:calculationLink xlink:type="extended" xlink:role="http://example.com/role/{rid}">'
                     f"{body}</link:calculationLink>")  # fmt: skip
    (folder / "fx_calculation.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<link:linkbase {XL}>{roleref}{"".join(links)}</link:linkbase>'
    )
    dlinks = []
    for rid, mems in spec.members.items():
        locs = ["StatementClassOfStockAxis", "ClassOfStockDomain", *mems]
        body = "".join(f'<link:loc xlink:type="locator" xlink:href="fx.xsd#e_{n}" xlink:label="{n}"/>' for n in locs)
        body += ('<link:definitionArc xlink:type="arc" xlink:arcrole="http://xbrl.org/int/dim/arcrole/dimension-domain" '
                 'xlink:from="StatementClassOfStockAxis" xlink:to="ClassOfStockDomain" order="1"/>')  # fmt: skip
        for i, m in enumerate(mems, 1):
            parent = mems[0] if spec.nested and i > 1 else "ClassOfStockDomain"
            body += ('<link:definitionArc xlink:type="arc" xlink:arcrole="http://xbrl.org/int/dim/arcrole/domain-member" '
                     f'xlink:from="{parent}" xlink:to="{m}" order="{i}"/>')  # fmt: skip
        dlinks.append(f'<link:definitionLink xlink:type="extended" xlink:role="http://example.com/role/{rid}">'
                      f"{body}</link:definitionLink>")  # fmt: skip
    arcroles = ('<link:arcroleRef arcroleURI="http://xbrl.org/int/dim/arcrole/dimension-domain" xlink:type="simple" '
                'xlink:href="http://www.xbrl.org/2005/xbrldt-2005.xsd#dimension-domain"/>'
                '<link:arcroleRef arcroleURI="http://xbrl.org/int/dim/arcrole/domain-member" xlink:type="simple" '
                'xlink:href="http://www.xbrl.org/2005/xbrldt-2005.xsd#domain-member"/>')  # fmt: skip
    (folder / "fx_definition.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<link:linkbase {XL}>{roleref}{arcroles}{"".join(dlinks)}</link:linkbase>'
    )
    contexts, units, body = {}, set(), []
    for n, (concept, period, value, decimals, member) in enumerate(spec.facts):
        key = (period, member)
        if key not in contexts:
            cid = f"c{len(contexts)}"
            seg = (f'<xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:{member}'
                   "</xbrldi:explicitMember></xbrli:segment>") if member else ""  # fmt: skip
            when = (f"<xbrli:startDate>{period.split('/')[0]}</xbrli:startDate><xbrli:endDate>{period.split('/')[1]}"
                    "</xbrli:endDate>") if "/" in period else f"<xbrli:instant>{period}</xbrli:instant>"  # fmt: skip
            contexts[key] = (cid, f'<xbrli:context id="{cid}"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">'
                                  f"0000000001</xbrli:identifier>{seg}</xbrli:entity><xbrli:period>{when}</xbrli:period>"
                                  "</xbrli:context>")  # fmt: skip
        unit = "shares" if concept.split(":")[1] in SHARES else "usd"
        units.add(unit)
        attrs = f'contextRef="{contexts[key][0]}" unitRef="{unit}" id="f{n}"'
        if value is None:
            body.append(f'<{concept} {attrs} xsi:nil="true"/>')
        else:
            body.append(f'<{concept} {attrs} decimals="{decimals}">{value}</{concept}>')
    unit_xml = {"usd": '<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>',
                "shares": '<xbrli:unit id="shares"><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unit>'}  # fmt: skip
    instance = ('<?xml version="1.0" encoding="UTF-8"?>\n<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" '
                f'{XL} xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" '
                'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                f'xmlns:us-gaap="{NS["us-gaap"]}" xmlns:dei="{NS["dei"]}">'
                '<link:schemaRef xlink:type="simple" xlink:href="fx.xsd"/>'
                '<link:schemaRef xlink:type="simple" xlink:href="dei.xsd"/>'
                + "".join(c for _, c in contexts.values()) + "".join(unit_xml[u] for u in sorted(units))
                + "".join(body) + "</xbrli:xbrl>")  # fmt: skip
    (folder / "fx.xml").write_text(instance)
    return folder


def snapshot(root: Path) -> tuple[Path, Path]:
    """An intact taxonomy snapshot (one placeholder file) and its manifest: the fixtures import nothing from it."""
    cache, manifest = root / "taxonomy", root / "manifests" / "MANIFEST.json"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "placeholder.txt").write_text("synthetic snapshot\n")
    taxonomy.record(cache, manifest)
    return cache, manifest
