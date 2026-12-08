"""Bounded DOV published descriptions and CPT records, not inferred lithology."""

import hashlib
import json
import math
import re

from .research_http import fetch
from .resource_research import xml, decode

HOST = "https://www.dov.vlaanderen.be"
LITH = HOST + "/geoserver/interpretaties/wfs"
CPT = HOST + "/geoserver/dov-pub/wfs"
LITH_LAYER = "interpretaties:lithologische_beschrijvingen"
CPT_LAYER = "dov-pub:Sonderingen"
TERMS = (
    "Databank Ondergrond Vlaanderen (DOV), published lithological descriptions "
    "or CPT; see https://www.dov.vlaanderen.be/ for source terms. Review reuse rights."
)
MAX_RECORDS = 6
MAX_XML = 384 * 1024
MAX_PAYLOAD = 2 * 1024**2
UNITS = {
    "lengte": "m",
    "diepte": "m",
    "qc": "MPa",
    "fs": "kPa",
    "u": "kPa",
    "Qt": "kN",
    "i": "degrees",
}


def kind(resource):
    key = (resource["endpoint"], resource["layer"], resource["protocol"])
    if key == (LITH, LITH_LAYER, "WFS"):
        return "interpretatie"
    if key == (CPT, CPT_LAYER, "WFS"):
        return "sondering"
    return None


def permanent_id(url, record_kind):
    match = re.fullmatch(
        re.escape(HOST) + "/data/" + record_kind + r"/([0-9]{4}-[0-9]{1,12})",
        url if isinstance(url, str) else "",
    )
    if not match:
        raise ValueError("Unrecognised DOV permanent identifier.")
    return match.group(1)


def number(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("Non-finite DOV measurement.")
    return value


def identity(node, key, typ):
    if (
        node.findtext("dataidentifier/permkey") != key
        or node.findtext("dataidentifier/uri") != HOST + "/data/" + typ + "/" + key
    ):
        raise ValueError("DOV record identity mismatch.")


def parse_description(root, header, key):
    nodes = root.findall("interpretaties/lithologischebeschrijving")
    if len(nodes) != 1:
        raise ValueError("Expected one published lithological description.")
    record = nodes[0]
    identity(record, key, "interpretatie")
    if header.get("Type_proef") != "Boring" or record.findtext("boring") != header.get(
        "Proefnummer"
    ):
        raise ValueError("Description does not match the borehole header.")
    permanent_id(header.get("Proeffiche"), "boring")
    total = number(header["diepte_tot_m"])
    if not 0 < total <= 10000:
        raise ValueError("Invalid reported borehole depth.")
    rows = []
    previous = 0
    for row in record.findall("laag"):
        top, base = number(row.findtext("van")), number(row.findtext("tot"))
        description = row.findtext("beschrijving")
        if not previous <= top < base <= total:
            raise ValueError("Overlapping or invalid DOV interval.")
        if not isinstance(description, str) or len(description) > 4000:
            raise ValueError("Unsupported DOV description.")
        previous = base
        rows.append({"from_m": top, "to_m": base, "description": description})
    if not rows or len(rows) > 1000:
        raise ValueError("No supported published depth intervals.")
    return dict(
        record_type="published_lithological_description",
        intervals=rows,
        depth_reference="Published borehole depth, not a surveyed trajectory",
        original_language="nl",
    )


def parse_cpt(root, header, key):
    nodes = root.findall("sondering")
    if len(nodes) != 1:
        raise ValueError("Expected one published CPT record.")
    record = nodes[0]
    identity(record, key, "sondering")
    if record.findtext("sondeernummer") != header.get("sondeernummer"):
        raise ValueError("CPT number differs from the header.")
    # Preserve the original reference point (may be a platform, not ground).
    point = record.find("ligging/{http://www.opengis.net/gml/3.2}Point")
    if point is None or point.get("srsName") != "urn:ogc:def:crs:EPSG::6190":
        raise ValueError("Unreviewed CPT coordinate reference.")
    coords = [number(v) for v in point.findtext("{http://www.opengis.net/gml/3.2}pos").split()]
    if len(coords) != 3 or any(
        abs(a - number(header[k])) > 0.1 for a, k in zip(coords, ("X_mL72", "Y_mL72", "Z_mTAW"))
    ):
        raise ValueError("CPT coordinates or elevation differ from header.")
    tests = record.findall("sondeonderzoek/penetratietest")
    if len(tests) != 1:
        raise ValueError("Multiple or missing penetration tests require review.")
    rows, previous = [], -1.0
    for row in tests[0].findall("meetdata"):
        # Length is not necessarily vertical depth. Never substitute it for depth.
        length = number(row.findtext("lengte"))
        if not 0 <= length <= 10000 or length <= previous:
            raise ValueError("CPT lengths are not strictly increasing.")
        previous = length
        values = {"lengte": length}
        for field in ("diepte", "qc", "fs", "u", "Qt", "i"):
            value = row.findtext(field)
            if value is not None and value.strip():
                values[field] = number(value)
        if "diepte" in values and values["diepte"] < 0:
            raise ValueError("Negative CPT depth.")
        rows.append(values)
    if not rows or len(rows) > 12000 or not any("qc" in row for row in rows):
        raise ValueError("No supported cone-resistance measurement series.")
    return dict(
        record_type="published_cpt_measurements",
        measurements=rows,
        units=UNITS,
        reference_point=record.findtext("ligging/metadata_hoogtebepaling/referentiepunt_type"),
        native_crs="EPSG:6190",
        native_coordinates=coords,
        note="Length is not vertical depth. Units follow DOV pydov documentation.",
    )


def enrich(resource, original, rows, cancel, download=fetch):
    typ = kind(resource)
    if typ is None:
        raise ValueError("Unsupported DOV detail resource.")
    # Retain source WFS bytes as UTF-8 text and each original XML, not only extracted data.
    collection = decode(original)
    collection["groundsurf_original_wfs"] = original.decode("utf-8")
    available = 0
    for feature in collection["features"]:
        if cancel():
            raise InterruptedError("Acquisition cancelled.")
        props = feature["properties"]
        detail = {"record_type": "location_or_header", "status": "requires review"}
        try:
            if feature["geometry"]["type"] != "Point":
                raise ValueError("Expected point observation.")
            url = props.get("Interpretatiefiche" if typ == "interpretatie" else "fiche")
            key = permanent_id(url, typ)
            # DOV's permanent XML URL redirects here. Construct only the verified fixed path.
            source = HOST + "/xdov/proxy/export/" + typ + "/" + key
            data = download(source, {}, cancel, MAX_XML)
            detail.update(
                source_url=source,
                xml_sha256=hashlib.sha256(data).hexdigest(),
                original_xml=data.decode("utf-8"),
            )
            root = xml(data)
            if root.tag != "{http://kern.schemas.dov.vlaanderen.be}dov-schema":
                raise ValueError("Unexpected DOV XML schema.")
            parsed = (
                parse_description(root, props, key)
                if typ == "interpretatie"
                else parse_cpt(root, props, key)
            )
            detail.update(parsed, status="acquired")
        except InterruptedError:
            raise
        except (ValueError, OSError, TypeError, KeyError, AttributeError, SyntaxError) as exc:
            detail["reason"] = str(exc)[:160]
        props["groundsurf_dov_detail"] = detail
        # Preserve earlier successful evidence if another record would exceed the total limit.
        payload = json.dumps(collection, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(payload) > MAX_PAYLOAD:
            props["groundsurf_dov_detail"] = {
                "record_type": "location_or_header",
                "status": "requires review",
                "reason": "Combined acquisition size limit; select a smaller area.",
            }
        elif detail["status"] == "acquired":
            available += 1
    payload = json.dumps(collection, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("DOV evidence exceeds the transfer size limit.")
    return payload, dict(
        kind="features",
        count=len(rows),
        limited=True,
        fields=sorted({k for row in rows for k in row["properties"]})[:100],
        details_acquired=available,
        details_unresolved=len(rows) - available,
        evidence_type=typ,
    )
