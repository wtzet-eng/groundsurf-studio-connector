"""Read the published GEUS report table. No script execution or inferred layers."""

import datetime
import hashlib
import math
import re
from urllib.parse import urlencode
from urllib.request import build_opener

from osgeo import osr
from .inference import NoRedirect

WFS = "https://data.geus.dk/geusmap/ows/25832.jsp"
REPORT = "https://data.geus.dk/JupiterWWW/borerapport.jsp?borid="
LAYER = "jupiter_lithologi_over_10m_dybe"


def supports(bounds):
    a, b, c, d = bounds
    return 8 <= a < c <= 12.8 and 54.55 <= b < d <= 57.8 and c - a <= 0.2 and d - b <= 0.2


def fetch(url):
    with build_opener(NoRedirect()).open(url, timeout=20) as response:
        raw = response.read(2 * 1024**2 + 1)
    if len(raw) > 2 * 1024**2:
        raise ValueError("GEUS response exceeds the size limit.")
    return raw


def parse_report(raw, ident, dgu, depth):
    from lxml import html

    doc = html.fromstring(raw.decode("utf-8"), parser=html.HTMLParser(no_network=True))
    if doc.xpath('//input[@id="borid"]/@value') != [ident] or not any(
        "".join(h.split()) == "DGUnr" + dgu for h in doc.xpath("//h3/text()")
    ):
        raise ValueError("Unexpected GEUS report identity.")
    fields = {}
    for row in doc.xpath("//tr[count(td)=2]"):
        name, value = [" ".join(c.text_content().split()) for c in row.xpath("./td")]
        if name in (
            "Datum, UTM-zone",
            "UTM koordinater i indberettet format",
            "Terrænkote",
            "Boringsdato",
        ):
            fields[name] = value
    metadata = dict(
        original_coordinate_reference=fields.get("Datum, UTM-zone"),
        original_coordinates=fields.get("UTM koordinater i indberettet format"),
        original_ground_reference=fields.get("Terrænkote"),
        observation_date=fields.get("Boringsdato"),
    )
    heights = re.findall(
        r"(?<![\d.,])(-?\d+(?:[.,]\d+)?)\s*m/DVR90\b", fields.get("Terrænkote", "")
    )
    if len(heights) == 1:
        metadata.update(
            reported_collar_m=float(heights[0].replace(",", ".")),
            vertical_datum="DVR90",
            collar_reference="Terrænkote (ground surface)",
        )
    tables = doc.xpath('//table[tr/th[normalize-space(.)="DGU-symbol"]]')
    if len(tables) != 1:
        return [], metadata
    table = tables[0]
    if table.xpath("./tr/th/text()") != [
        "Top*",
        "Bund*",
        "Top**",
        "Bund**",
        "DGU-symbol",
        "Beskrivelse",
    ]:
        raise ValueError("Unknown GEUS geology table.")
    if "*meter under terræn" not in " ".join(table.getparent().getparent().text_content().split()):
        raise ValueError("Unknown depth convention.")
    intervals = []
    for row in table.xpath("./tr[td]"):
        cells = [" ".join(c.text_content().split()) for c in row.xpath("./td")]
        if len(cells) != 6:
            raise ValueError("Unexpected GEUS geology row.")
        top, bottom = (float(v.replace(",", ".")) for v in cells[:2])
        if not (0 <= top < bottom <= depth and (not intervals or top >= intervals[-1]["to_m"])):
            raise ValueError("Invalid GEUS depth boundaries.")
        intervals.append(dict(from_m=top, to_m=bottom, unit=cells[4], description=cells[5]))
    return intervals, metadata


def query(bounds, native, cancel=lambda: False):
    from lxml import etree

    if not supports(bounds) or len(native) != 4 or not all(map(math.isfinite, native)):
        raise ValueError("Choose a small area within the Danish pilot.")
    if cancel():
        raise InterruptedError("GEUS search cancelled.")
    params = dict(
        service="WFS",
        version="1.0.0",
        request="GetFeature",
        typeName=LAYER,
        maxFeatures=13,
        BBOX=",".join(map(str, native)),
    )
    raw = fetch(WFS + "?" + urlencode(params))
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("Unexpected GEUS XML declaration.")
    doc = etree.fromstring(raw, etree.XMLParser(no_network=True, resolve_entities=False))
    if doc.tag != "{http://www.opengis.net/wfs}FeatureCollection":
        raise ValueError("Unexpected GEUS feature response.")
    src, dst = osr.SpatialReference(), osr.SpatialReference()
    src.ImportFromEPSG(25832)
    dst.ImportFromEPSG(4326)
    dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    transform = osr.CoordinateTransformation(src, dst)
    rows = doc.findall(".//{http://mapserver.gis.umn.edu/mapserver}" + LAYER)
    features, failed = [], 0
    for row in rows[:12]:
        if cancel():
            raise InterruptedError("GEUS search cancelled.")
        try:
            ident = row.findtext("{*}id_hidden") or ""
            dgu = row.findtext("{*}dgunr") or ""
            if not re.fullmatch(r"[0-9]{1,10}", ident) or not re.fullmatch(
                r"[0-9]{1,5}\.[0-9A-Za-z]{1,10}", dgu
            ):
                raise ValueError("Invalid GEUS identity.")
            point = row.find(".//{http://www.opengis.net/gml}Point")
            if point is None or point.get("srsName") != "EPSG:25832":
                raise ValueError("Unknown GEUS coordinates.")
            x, y = map(float, point.findtext("{*}coordinates").split(","))
            lon, lat, _ = transform.TransformPoint(x, y)
            if not (bounds[0] <= lon <= bounds[2] and bounds[1] <= lat <= bounds[3]):
                continue
            depth = float(row.findtext("{*}dybde_num"))
            if not math.isfinite(depth) or depth <= 0:
                raise ValueError("Invalid depth.")
            props = dict(
                borehole_id=dgu,
                native_crs="EPSG:25832",
                native_x_m=x,
                native_y_m=y,
                survey="GEUS Jupiter",
                source=WFS,
                profile_url=REPORT + ident,
                reported_length_m=depth,
                reported_collar_m=None,
                vertical_datum=None,
                record_type="profile_document_link",
                intervals=[],
            )
            try:
                report = fetch(REPORT + ident)
                intervals, metadata = parse_report(report, ident, dgu, depth)
                props.update(metadata, intervals=intervals)
                props["source_sha256"] = hashlib.sha256(report).hexdigest()
                if props["intervals"]:
                    props["record_type"] = "structured_profile"
            except (OSError, ValueError):
                failed += 1
            features.append(
                dict(
                    type="Feature",
                    geometry=dict(type="Point", coordinates=[lon, lat]),
                    properties=props,
                )
            )
        except (TypeError, ValueError, AttributeError):
            failed += 1
    return dict(
        type="FeatureCollection",
        features=features,
        groundsurf=dict(
            source=WFS,
            attribution="Geological Survey of Denmark and Greenland (GEUS), Jupiter",
            retrieved_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            licence="Consult GEUS source conditions before redistribution.",
            invalid_records=failed,
            limit_reached=len(rows) > 12,
            limitations="Selected >10 m lithology layer; non-exhaustive.",
        ),
    )
