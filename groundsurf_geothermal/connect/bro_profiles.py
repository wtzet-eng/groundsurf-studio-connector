"""Bounded Dutch BRO BHR-GT pilot: actual recorded intervals, not inferred geology."""

import csv
import datetime
import hashlib
from importlib.util import find_spec
import math
import re
from urllib.parse import urlencode
from urllib.request import Request, build_opener
from .inference import request, NoRedirect

WMS = "https://service.pdok.nl/tno/bro-geotechnisch-booronderzoek-geharmoniseerd/wms/v1_0"
BRO = "https://publiek.broservices.nl/sr/bhrgt/v2/objects/"
CREDIT = "Basisregistratie Ondergrond (BRO), BHR-GT; PDOK"
TERMS = "https://data.overheid.nl/dataset/42050-bro---geotechnisch-booronderzoek--bhr-gt--as-is"
MAX_PROFILES = 12
HEADER = "borehole_id,x_m,y_m,collar_z_m,from_depth_m,to_depth_m,unit,source,crs,vertical_datum"


def supports_bro(b):
    return len(b) == 4 and 3.2 <= b[0] < b[2] <= 7.3 and 50.7 <= b[1] < b[3] <= 53.7


def parse_profile(raw, ident, xy):
    # lxml is available on the tested QGIS installation. Fail clearly elsewhere.
    try:
        from lxml import etree
    except ImportError as exc:
        raise ValueError("BRO profile import requires the QGIS Python lxml component.") from exc
    if len(raw) > 2 * 1024 * 1024 or not re.fullmatch(r"BHR[0-9]{12}", ident):
        raise ValueError("Unsupported BRO document.")
    # Accept only UTF-8, reject DTD/entity declarations, disable external resolution.
    text = raw.decode("utf-8")
    if "\x00" in text or "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("Unsafe XML declaration.")
    try:
        tree = etree.fromstring(
            raw,
            parser=etree.XMLParser(
                resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False
            ),
        )
    except etree.XMLSyntaxError as exc:
        raise ValueError("Invalid BRO XML document.") from exc

    def nodes(parent, name):
        return parent.xpath("./*[local-name()=$n]", n=name) if parent is not None else []

    def child(parent, name):
        found = nodes(parent, name)
        return found[0] if len(found) == 1 else None

    def value(parent, name):
        item = child(parent, name)
        return (item.text or "").strip() if item is not None else ""

    def metre(parent, name):
        item = child(parent, name)
        if item is None or item.get("uom") != "m":
            raise ValueError("Missing metre units.")
        n = float(item.text)
        if not math.isfinite(n):
            raise ValueError("Invalid depth/elevation.")
        return n

    objects = tree.xpath("//*[local-name()='BHR_GT_O']")
    if len(objects) != 1 or value(objects[0], "broId") != ident:
        raise ValueError("BRO identity mismatch.")
    obj = objects[0]
    hist = child(obj, "registrationHistory")
    if hist is None or value(hist, "deregistered") != "nee" or value(hist, "underReview") != "nee":
        raise ValueError("Registration unavailable or under review.")
    pts = obj.xpath(
        "./*[local-name()='deliveredLocation']/*[local-name()='location']/*[local-name()='Point']"
    )
    std = obj.xpath("./*[local-name()='standardizedLocation']/*[local-name()='location']")
    if len(pts) != 1 or pts[0].get("srsName") != "urn:ogc:def:crs:EPSG::28992":
        raise ValueError("Unsupported original horizontal CRS.")
    if len(std) != 1 or std[0].get("srsName") != "urn:ogc:def:crs:EPSG::4258":
        raise ValueError("Unsupported standardized CRS.")
    x, y = map(float, value(pts[0], "pos").split())
    lat, lon = map(float, value(std[0], "pos").split())
    if (
        not all(map(math.isfinite, (x, y, lat, lon)))
        or abs(lon - xy[0]) > 1e-6
        or abs(lat - xy[1]) > 1e-6
    ):
        raise ValueError("Source location mismatch.")
    vertical = child(obj, "deliveredVerticalPosition")
    if (
        vertical is None
        or value(vertical, "verticalDatum") != "NAP"
        or value(vertical, "localVerticalReferencePoint") != "maaiveld"
    ):
        raise ValueError("Unsupported collar reference; not exported for modelling.")
    collar = metre(vertical, "offset")
    boring = child(obj, "boring")
    depth = metre(boring, "finalDepthBoring")
    if not 0 < depth <= 150:
        raise ValueError("Unsupported final depth.")
    logs = obj.xpath(
        "./*[local-name()='boreholeSampleDescription']/*[local-name()='descriptiveBoreholeLog']"
    )
    if len(logs) != 1:
        raise ValueError("No single descriptive log.")
    intervals = []
    for layer in nodes(logs[0], "layer"):
        top, bottom = metre(layer, "upperBoundary"), metre(layer, "lowerBoundary")
        if not 0 <= top < bottom <= depth + 1e-7:
            raise ValueError("Invalid logged interval.")
        soil = child(layer, "soil")
        label = (
            (value(soil, "geotechnicalSoilName") or value(soil, "soilNameNEN5104"))
            if soil is not None
            else ""
        )
        if not label or len(label) > 100 or not re.fullmatch(r"[A-Za-z0-9_-]+", label):
            continue
        intervals.append({"from_m": top, "to_m": bottom, "unit": label})
    intervals.sort(key=lambda a: a["from_m"])
    if (
        not intervals
        or len(intervals) > 200
        or any(a["to_m"] > b["from_m"] + 1e-7 for a, b in zip(intervals, intervals[1:]))
    ):
        raise ValueError("No usable non-overlapping soil intervals.")
    return {
        "borehole_id": ident,
        "record_type": "structured_profile",
        "reported_length_m": depth,
        "reported_collar_m": collar,
        "vertical_datum": "NAP",
        "native_crs": "EPSG:28992",
        "native_x_m": x,
        "native_y_m": y,
        "intervals": intervals,
        "intervals_available": True,
        "source": BRO,
        "source_url": BRO + ident,
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "survey": "BRO BHR-GT",
        "attribution": CREDIT,
        "quality_regime": value(obj, "qualityRegime"),
        "observation_date": value(child(boring, "boringStartDate"), "date") or None,
        "report_date": value(child(obj, "researchReportDate"), "date") or None,
        "collar_reference": "maaiveld",
    }


def query_bro(bounds, cancel=lambda: False):
    if find_spec("lxml") is None:
        raise ValueError("BRO profile import requires the QGIS Python lxml component.")
    if not supports_bro(bounds) or max(bounds[2] - bounds[0], bounds[3] - bounds[1]) > 0.15:
        raise ValueError("Choose a smaller local area in the Netherlands.")
    candidates = {}
    # WMS point sampling, deliberately not represented as exhaustive coverage.
    for fx, fy in ((0.5, 0.5), (0.2, 0.2), (0.8, 0.8), (0.2, 0.8), (0.8, 0.2)):
        if cancel():
            raise InterruptedError("Search cancelled.")
        x = bounds[0] + fx * (bounds[2] - bounds[0])
        y = bounds[1] + fy * (bounds[3] - bounds[1])
        params = dict(
            SERVICE="WMS",
            VERSION="1.3.0",
            REQUEST="GetFeatureInfo",
            LAYERS="GE.Borehole",
            QUERY_LAYERS="GE.Borehole",
            CRS="EPSG:4326",
            BBOX=f"{y-.03},{x-.03},{y+.03},{x+.03}",
            WIDTH=100,
            HEIGHT=100,
            I=50,
            J=50,
            INFO_FORMAT="application/json",
            FEATURE_COUNT=20,
        )
        data = request(WMS + "?" + urlencode(params), timeout=15)
        if (
            data.get("type") != "FeatureCollection"
            or data.get("crs", {}).get("properties", {}).get("name")
            != "urn:ogc:def:crs:OGC:1.3:CRS84"
        ):
            raise ValueError("Unexpected BRO discovery response.")
        for f in data["features"][:20]:
            p = f.get("properties") or {}
            g = f.get("geometry") or {}
            xy = g.get("coordinates")
            ident = p.get("inspireId")
            if (
                isinstance(ident, str)
                and re.fullmatch(r"BHR[0-9]{12}", ident)
                and g.get("type") == "Point"
                and isinstance(xy, list)
                and len(xy) == 2
                and all(isinstance(v, (float, int)) and math.isfinite(v) for v in xy)
                and bounds[0] <= xy[0] <= bounds[2]
                and bounds[1] <= xy[1] <= bounds[3]
            ):
                candidates[ident] = xy
    result, originals, failed = [], {}, 0
    for ident, xy in sorted(candidates.items())[:MAX_PROFILES]:
        if cancel():
            raise InterruptedError("Search cancelled.")
        try:
            with build_opener(NoRedirect()).open(Request(BRO + ident), timeout=15) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
            p = parse_profile(raw, ident, xy)
            originals[ident] = raw.decode("utf-8")
            result.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": xy},
                    "properties": p,
                }
            )
        except (ValueError, OSError, TypeError):
            failed += 1
    if cancel():
        raise InterruptedError("Search cancelled.")
    return {
        "type": "FeatureCollection",
        "features": result,
        "original_xml": originals,
        "groundsurf": {
            "source": BRO,
            "attribution": CREDIT,
            "retrieved_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "query_bounds_wgs84": bounds,
            "discovery": WMS,
            "licence": "CC0-1.0 (public BHR-GT dataset metadata)",
            "terms": TERMS,
            "limit_reached": len(candidates) > MAX_PROFILES,
            "invalid_records": failed,
            "limitations": (
                "Non-exhaustive WMS sampling; unsupported profiles excluded. "
                "Original RD/NAP coordinates retained. Gaps are not filled."
            ),
        },
    }


def write_profiles(data, folder):
    originals = data["original_xml"]
    with (folder / "borehole-intervals.csv").open("x", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER.split(","))
        for f in data["features"]:
            p = f["properties"]
            ident = p["borehole_id"]
            if not re.fullmatch(r"BHR[0-9]{12}", ident):
                raise ValueError("Invalid source identifier.")
            raw = originals[ident].encode("utf-8")
            if hashlib.sha256(raw).hexdigest() != p["source_sha256"]:
                raise ValueError("Original source checksum mismatch.")
            (folder / (ident + ".xml")).write_bytes(raw)
            for row in p["intervals"]:
                writer.writerow(
                    [
                        ident,
                        p["native_x_m"],
                        p["native_y_m"],
                        p["reported_collar_m"],
                        row["from_m"],
                        row["to_m"],
                        row["unit"],
                        p["source_url"],
                        "EPSG:28992",
                        "NAP",
                    ]
                )
