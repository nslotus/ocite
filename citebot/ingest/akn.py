"""Write and read Akoma Ntoso 3.0 files for one expression.

FRBRWork / FRBRExpression / FRBRManifestation carry the identity; meta/proprietary
carries our fields (licence, translation, consolidated, source format and the rest);
the body holds one element per provision with eId, num, heading and content.
read_akn(write_akn(...)) gives back equal objects for every model field.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from citebot.model import Expression, Provision, Work

AKN = "http://docs.oasis-open.org/legaldocml/ns/akn/3.0"
OF = "urn:onfile:akn-proprietary:1"
ET.register_namespace("", AKN)
ET.register_namespace("of", OF)

_ELEMENT = {"art": "article", "para": "paragraph", "sec": "section", "point": "point", "rule": "rule"}
_BOOL = {True: "true", False: "false"}


def _a(tag: str) -> str:
    return f"{{{AKN}}}{tag}"


def _o(tag: str) -> str:
    return f"{{{OF}}}{tag}"


def write_akn(work: Work, expr: Expression, provisions: list[Provision], path: Path) -> Path:
    root = ET.Element(_a("akomaNtoso"))
    act = ET.SubElement(root, _a("act"), {"name": work.doc_type})
    meta = ET.SubElement(act, _a("meta"))
    ident = ET.SubElement(meta, _a("identification"), {"source": "#onfile"})

    frbr_work = ET.SubElement(ident, _a("FRBRWork"))
    ET.SubElement(frbr_work, _a("FRBRthis"), {"value": f"{work.work_uri}/!main"})
    ET.SubElement(frbr_work, _a("FRBRuri"), {"value": work.work_uri})
    ET.SubElement(frbr_work, _a("FRBRalias"), {"name": "native_id", "value": work.native_id})
    ET.SubElement(frbr_work, _a("FRBRalias"), {"name": "short_name", "value": work.short_name})
    ET.SubElement(frbr_work, _a("FRBRdate"), {"date": expr.version_date, "name": "version"})
    ET.SubElement(frbr_work, _a("FRBRauthor"), {"href": f"#{work.jurisdiction}"})
    ET.SubElement(frbr_work, _a("FRBRcountry"), {"value": work.jurisdiction})
    ET.SubElement(frbr_work, _a("FRBRname"), {"value": work.title})

    frbr_expr = ET.SubElement(ident, _a("FRBRExpression"))
    ET.SubElement(frbr_expr, _a("FRBRthis"), {"value": f"{expr.expr_uri}/!main"})
    ET.SubElement(frbr_expr, _a("FRBRuri"), {"value": expr.expr_uri})
    ET.SubElement(frbr_expr, _a("FRBRdate"), {"date": expr.version_date, "name": "version"})
    ET.SubElement(frbr_expr, _a("FRBRauthor"), {"href": f"#{work.jurisdiction}"})
    ET.SubElement(frbr_expr, _a("FRBRauthoritative"), {"value": _BOOL[expr.authoritative]})
    ET.SubElement(frbr_expr, _a("FRBRlanguage"), {"language": expr.language})

    frbr_man = ET.SubElement(ident, _a("FRBRManifestation"))
    ET.SubElement(frbr_man, _a("FRBRthis"), {"value": f"{expr.expr_uri}/!main.xml"})
    ET.SubElement(frbr_man, _a("FRBRuri"), {"value": f"{expr.expr_uri}.akn"})
    ET.SubElement(frbr_man, _a("FRBRdate"), {"date": expr.version_date, "name": "transform"})
    ET.SubElement(frbr_man, _a("FRBRauthor"), {"href": "#onfile"})
    ET.SubElement(frbr_man, _a("FRBRformat"), {"value": "application/akn+xml"})

    proprietary = ET.SubElement(meta, _a("proprietary"), {"source": "#onfile"})
    ET.SubElement(proprietary, _o("work"), {
        "jurisdiction": work.jurisdiction,
        "docType": work.doc_type,
        "officialLanguages": " ".join(work.official_languages),
    })
    ET.SubElement(proprietary, _o("expression"), {
        "licence": expr.licence_id,
        "translation": expr.translation,
        "consolidated": _BOOL[expr.consolidated],
        "sourceFormat": expr.source_format,
        "sourceUrl": expr.source_url,
        "inForceFrom": expr.in_force_from,
        "inForceTo": expr.in_force_to,
        "fetchedAt": expr.fetched_at,
        "contentHash": expr.content_hash,
        "eli": expr.eli,
    })
    ET.SubElement(proprietary, _o("note")).text = expr.note

    body = ET.SubElement(act, _a("body"))
    emitted: dict[str, ET.Element] = {}
    for index, provision in enumerate(provisions):
        parent = emitted.get(provision.parent_eid, body) if provision.parent_eid else body
        element = ET.SubElement(parent, _a(_element_for(provision.eid)), _provision_attrs(provision, index))
        if _element_for(provision.eid) == "hcontainer":
            element.set("name", provision.eid.split("__")[-1].split("_")[0])
        ET.SubElement(element, _a("num")).text = provision.num
        ET.SubElement(element, _a("heading")).text = provision.heading
        content = ET.SubElement(element, _a("content"))
        ET.SubElement(content, _a("p")).text = provision.text
        emitted[provision.eid] = element

    path.parent.mkdir(parents=True, exist_ok=True)
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    tree.write(path, encoding="utf-8", xml_declaration=True)
    return path


def read_akn(path: Path) -> tuple[Work, Expression, list[Provision]]:
    root = ET.parse(path).getroot()
    act = root.find(_a("act"))
    if act is None:
        raise ValueError(f"No <act> in {path}")
    ident = act.find(f"{_a('meta')}/{_a('identification')}")
    frbr_work = ident.find(_a("FRBRWork"))
    frbr_expr = ident.find(_a("FRBRExpression"))
    proprietary = act.find(f"{_a('meta')}/{_a('proprietary')}")
    of_work = proprietary.find(_o("work"))
    of_expr = proprietary.find(_o("expression"))
    aliases = {alias.get("name"): alias.get("value", "") for alias in frbr_work.findall(_a("FRBRalias"))}
    languages = of_work.get("officialLanguages", "")

    work = Work(
        work_uri=frbr_work.find(_a("FRBRuri")).get("value"),
        jurisdiction=of_work.get("jurisdiction"),
        doc_type=of_work.get("docType"),
        native_id=aliases.get("native_id", ""),
        short_name=aliases.get("short_name", ""),
        title=frbr_work.find(_a("FRBRname")).get("value", ""),
        official_languages=tuple(languages.split()) if languages else (),
    )
    note = proprietary.find(_o("note"))
    expression = Expression(
        expr_uri=frbr_expr.find(_a("FRBRuri")).get("value"),
        work_uri=work.work_uri,
        language=frbr_expr.find(_a("FRBRlanguage")).get("language"),
        version_date=frbr_expr.find(_a("FRBRdate")).get("date"),
        authoritative=frbr_expr.find(_a("FRBRauthoritative")).get("value") == "true",
        translation=of_expr.get("translation", ""),
        in_force_from=of_expr.get("inForceFrom", ""),
        in_force_to=of_expr.get("inForceTo", ""),
        consolidated=of_expr.get("consolidated") == "true",
        source_url=of_expr.get("sourceUrl", ""),
        source_format=of_expr.get("sourceFormat", ""),
        licence_id=of_expr.get("licence", ""),
        fetched_at=of_expr.get("fetchedAt", ""),
        content_hash=of_expr.get("contentHash", ""),
        note=(note.text or "") if note is not None else "",
        eli=of_expr.get("eli", ""),
    )
    found: list[tuple[int, Provision]] = []

    def walk(element: ET.Element, parent_eid: str) -> None:
        for child in element:
            eid = child.get("eId")
            if not eid:
                continue
            num = child.find(_a("num"))
            heading = child.find(_a("heading"))
            paragraph = child.find(f"{_a('content')}/{_a('p')}")
            found.append((int(child.get(_o("seq"), "0")), Provision(
                expr_uri=expression.expr_uri,
                eid=eid,
                num=(num.text or "") if num is not None else "",
                heading=(heading.text or "") if heading is not None else "",
                text=(paragraph.text or "") if paragraph is not None else "",
                parent_eid=child.get(_o("parent"), parent_eid),
                sort_key=child.get(_o("sortKey"), ""),
                as_of=child.get(_o("asOf"), ""),
                text_hash=child.get(_o("textHash"), ""),
            )))
            walk(child, eid)

    walk(act.find(_a("body")), "")
    found.sort(key=lambda pair: pair[0])
    return work, expression, [provision for _seq, provision in found]


def _element_for(eid: str) -> str:
    prefix = eid.split("__")[-1].split("_")[0]
    return _ELEMENT.get(prefix, "hcontainer")


def _provision_attrs(provision: Provision, index: int) -> dict[str, str]:
    attrs = {
        "eId": provision.eid,
        _o("seq"): str(index),
        _o("sortKey"): provision.sort_key,
        _o("asOf"): provision.as_of,
        _o("textHash"): provision.text_hash,
    }
    if provision.parent_eid:
        # Kept even when nested, so a parent missing from the file still round-trips.
        attrs[_o("parent")] = provision.parent_eid
    return attrs
