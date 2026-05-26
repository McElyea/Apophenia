from __future__ import annotations

import xml.etree.ElementTree as ET

import defusedxml.ElementTree as dET
from defusedxml.common import DefusedXmlException

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"

ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)


def local_name(value: str) -> str:
    return value.split("}")[-1] if "}" in value else value


def sanitize_svg(svg_string: str) -> str | None:
    try:
        root = dET.fromstring(svg_string)
    except (DefusedXmlException, ET.ParseError, ValueError):
        return None
    if local_name(str(root.tag)).lower() != "svg":
        return None
    parent_map = {child: parent for parent in root.iter() for child in parent}
    to_remove = []
    for el in root.iter():
        tag = local_name(str(el.tag)).lower()
        if tag in {"script", "foreignobject"}:
            to_remove.append(el)
            continue
        for attr_key in list(el.attrib):
            local = local_name(str(attr_key)).lower()
            value = str(el.attrib.get(attr_key) or "")
            if local.startswith("on"):
                del el.attrib[attr_key]
            elif local == "href" and not value.startswith("#"):
                del el.attrib[attr_key]
    for el in to_remove:
        parent = parent_map.get(el)
        if parent is not None:
            parent.remove(el)
    return ET.tostring(root, encoding="unicode")
