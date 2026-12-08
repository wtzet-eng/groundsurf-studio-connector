"""Catalogue, service inspection and bounded acquisitions. No inference dependency."""

import datetime
import hashlib
import json
import math
from pathlib import Path
import re
from urllib.parse import quote
from .research_http import fetch, decode, endpoint

SEARCH = "https://www.arcgis.com/sharing/rest/search"
DOV = "https://www.dov.vlaanderen.be/geoserver/dov-pub/wfs"
PGI = "https://cbdgmapa.pgi.gov.pl/arcgis/services/kartografia/smgp50k/MapServer/WMSServer"
PROTOCOLS = ("WMS", "WFS", "OGC API Features", "ArcGIS")
STATES = (
    "discovered",
    "inspected",
    "awaiting review",
    "verified",
    "temporarily unavailable",
    "requires revalidation",
    "retired",
)


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def area(bounds):
    if (
        len(bounds) != 4
        or not all(type(v) in (float, int) and math.isfinite(v) for v in bounds)
        or not -180 <= bounds[0] < bounds[2] <= 180
        or not -90 <= bounds[1] < bounds[3] <= 90
    ):
        raise ValueError("Choose a valid WGS84 investigation extent.")
    return ",".join(format(v, ".8f") for v in bounds)


def clean(s, limit=200):
    return " ".join(re.sub(r"<[^>]*>", " ", str(s or "")[:4096]).split())[:limit]


def resource(title, publisher, url, protocol, licence="", layer="", country=""):
    endpoint(url)
    return dict(
        title=clean(title),
        publisher=clean(publisher),
        endpoint=url,
        protocol=protocol,
        licence=clean(licence, 500),
        layer=layer,
        country=country,
    )


def explicitly_non_terrestrial(title):
    """Exclude explicitly planetary geology, not infer planetary identity from CRS."""
    return bool(
        re.search(
            r"\b(?:mars(?:ian)?|martian|lunar|venusian|mercurian)\s+"
            r"(?:geolog\w*|geologic\w*|terrain|surface|topograph\w*|map\w*)\b"
            r"|\b(?:geolog\w*|terrain|topograph\w*)\s+of\s+(?:mars|venus|mercury|the moon)\b",
            str(title or "")[:4000],
            re.I,
        )
    )


def canadian_area(bounds):
    # Broad geographic screening, not an administrative boundary.
    return (bounds[0] < -51 and bounds[2] > -142 and
            bounds[1] < 84 and bounds[3] > 41)


def regional_candidate(row, bounds):
    """Exclude explicitly Canadian regional data outside Canadian coverage.

    Global/unknown services still require a bounded local sample. Do not
    infer coverage solely from an ArcGIS global/default bounding box.
    """
    from .discovery_context import context
    local = context(bounds)
    if canadian_area(bounds) and (local is None or "CA" in local[0]):
        return True
    from urllib.parse import urlsplit
    try:
        host = urlsplit(row.get("endpoint") or row.get("url") or "").hostname or ""
    except (ValueError, TypeError, AttributeError):
        return False
    text = " ".join(str(row.get(k) or "")[:1000] for k in
                    ("title", "publisher", "orgName", "owner"))
    canada = (row.get("country") == "CA" or
              host == "open.canada.ca" or host.endswith((".gov.yk.ca", ".gov.bc.ca")) or host == "gov.yk.ca" or
              bool(re.search(r"\b(?:Yukon|Government of Canada|Natural Resources Canada|"
                             r"Geological Survey of Canada|Northwest Territories|Nunavut)\b",
                             text, re.I)))
    return not canada


def extent_quality(extent, bounds):
    """-1 outside, 0 unknown/global/projected, 1 credible advertised regional extent.
    The extent remains metadata, never evidence of actual observations."""
    try:
        (w, s), (e, n) = extent
        if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
            return 0
        if e < bounds[0] or w > bounds[2] or n < bounds[1] or s > bounds[3]:
            return -1
        return int(e-w < 100 and n-s < 70)
    except (ValueError, TypeError):
        return 0


def search_resources(bounds, terms, cancel, scoped=False):
    bbox = area(bounds)
    words = re.findall(r"[^\W\d_][\w-]{1,30}", terms, re.UNICODE)[:8]
    if not words:
        raise ValueError("Enter a scientific search term.")
    results = []
    if 2.4 < bounds[0] < 6 and 50.65 < bounds[1] < 51.55:
        results.append(
            resource("DOV · boringen", "Databank Ondergrond Vlaanderen", DOV, "WFS", country="BE")
        )
    if 14 < bounds[0] < 24.3 and 49 < bounds[1] < 55:
        results.extend(
            [
                resource("CBDG · geological maps", "PGI-PIB", PGI, "WMS", country="PL"),
                resource(
                    "CBDG · collections",
                    "PGI-PIB",
                    "https://ogcapi.pgi.gov.pl",
                    "OGC API Features",
                    country="PL",
                ),
            ]
        )
    q = (
        "("
        + " AND ".join('"' + w + '"' for w in words)
        + ') AND type:"Feature Service" AND access:public'
    )
    try:
        data = decode(fetch(SEARCH, dict(q=q, bbox=bbox, num=12, f="json"), cancel))
        if not isinstance(data.get("results"), list):
            raise ValueError("Catalogue response has no result list.")
        omitted = 0
        for item in sorted(
            (i for i in data["results"] if isinstance(i, dict)),
            key=lambda i: (-extent_quality(i.get("extent"), bounds),
                           i.get("contentStatus") != "public_authoritative")
        ):
            if (item.get("access") != "public" or explicitly_non_terrestrial(item.get("title"))
                    or not regional_candidate(item, bounds)):
                continue
            # The catalogue sometimes reports global or projected extents. A valid
            # non-overlapping geographic extent excludes the candidate; otherwise
            # coverage is uncertain until a local sample is read.
            extent = item.get("extent")
            if scoped and extent_quality(extent, bounds) == 0:
                omitted += 1
                continue
            try:
                (west, south), (east, north) = extent
                if (
                    -180 <= west <= east <= 180
                    and -90 <= south <= north <= 90
                    and (
                        east < bounds[0]
                        or west > bounds[2]
                        or north < bounds[1]
                        or south > bounds[3]
                    )
                ):
                    continue
            except (TypeError, ValueError):
                pass
            url = item.get("url", "")
            if not re.fullmatch(
                r"https://[^?#]+/(?:MapServer|FeatureServer)(?:/\d+)?", url or "", re.I
            ):
                continue
            try:
                r = resource(
                    item.get("title"),
                    item.get("orgName") or item.get("owner") or "Unverified catalogue publisher",
                    url,
                    "ArcGIS",
                    item.get("licenseInfo"),
                )
            except ValueError:
                continue
            if r not in results:
                results.append(r)
            if len(results) >= 8:
                break
        note = "Catalogue rankings and published extents require local verification."
        if omitted:
            note += f" {omitted} global, projected or unknown extent records omitted from the guided local shortlist; manual search remains available."
        return results, note
    except (ValueError, OSError) as exc:
        if isinstance(exc, InterruptedError):
            raise
        return results, f"Catalogue search incomplete: {exc}"


def xml(raw):
    from lxml import etree

    text = raw.decode("utf-8-sig")
    if "\x00" in text or "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("Unsupported service metadata declaration.")
    return etree.fromstring(
        raw, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    )


def inspect_service(r, cancel):
    url, p = r["endpoint"], r["protocol"]
    if p == "ArcGIS":
        d = decode(fetch(url, {"f": "json"}, cancel))
        if "error" in d:
            raise ValueError("Service metadata unavailable.")
        if "fields" in d and re.search(r"/\d+$", url):
            layers = [(url.rsplit("/", 1)[1], d.get("name", r["title"]))]
        else:
            layers = [
                (str(t["id"]), t["name"]) for t in d.get("layers", []) if type(t.get("id")) is int
            ]
        return layers[:400], clean(d.get("copyrightText")), clean(d.get("description"), 400)
    if p == "OGC API Features":
        d = decode(fetch(url.rstrip("/") + "/collections", {"f": "json"}, cancel))
        return (
            [(str(t["id"]), clean(t.get("title") or t["id"])) for t in d["collections"][:400]],
            "",
            "Collection listings only.",
        )
    doc = xml(
        fetch(
            url,
            dict(service=p, request="GetCapabilities", version="2.0.0" if p == "WFS" else "1.3.0"),
            cancel,
            6 * 1024**2,
        )
    )
    if doc.tag.split("}")[-1] not in (
        "WFS_Capabilities",
        "WMS_Capabilities",
        "WMT_MS_Capabilities",
    ):
        raise ValueError("Unexpected OGC capabilities document.")
    tag = "FeatureType" if p == "WFS" else "Layer"
    layers = [
        (e.findtext("{*}Name"), clean(e.findtext("{*}Title")))
        for e in doc.findall(".//{*}" + tag)
        if e.findtext("{*}Name")
    ]
    return (
        layers[:1200],
        clean(doc.findtext(".//{*}Fees")) + " " + clean(doc.findtext(".//{*}AccessConstraints")),
        clean(doc.findtext(".//{*}Abstract"), 400),
    )


def read_records(r, bounds, count, cancel):
    bbox = area(bounds)
    layer = r["layer"]
    if not re.fullmatch(r"[\w.:-]{1,200}", layer):
        raise ValueError("Unsupported layer identifier.")
    url = r["endpoint"].rstrip("/")
    p = r["protocol"]
    if p == "WFS":
        params = dict(
            service="WFS",
            version="2.0.0",
            request="GetFeature",
            typeNames=layer,
            bbox=bbox + ",urn:ogc:def:crs:OGC:1.3:CRS84",
            srsName="urn:ogc:def:crs:OGC:1.3:CRS84",
            count=count,
            outputFormat="application/json",
        )
    elif p == "OGC API Features":
        url += "/collections/" + quote(layer, safe="") + "/items"
        params = dict(bbox=bbox, limit=count, f="json")
    elif p == "ArcGIS":
        if not layer.isdecimal():
            raise ValueError("Unsupported ArcGIS layer.")
        if re.search(r"/\d+$", url):
            if url.rsplit("/", 1)[1] != layer:
                raise ValueError("Selected ArcGIS layer differs from endpoint.")
        else:
            url += "/" + layer
        url += "/query"
        west, south, east, north = bounds
        ring = [[west, south], [west, north], [east, north], [east, south], [west, south]]
        params = dict(
            where="1=1",
            geometry=json.dumps({"rings": [ring], "spatialReference": {"wkid": 4326}}),
            geometryType="esriGeometryPolygon",
            inSR=4326,
            outSR=4326,
            spatialRel="esriSpatialRelIntersects",
            outFields="*",
            resultRecordCount=count,
            f="geojson",
        )
    else:
        raise ValueError("This protocol supplies map images.")
    raw = fetch(url, params, cancel)
    doc = decode(raw)
    crs = doc.get("crs")
    crs_name = crs.get("properties", {}).get("name") if crs else None
    if (
        crs
        and not (p == "ArcGIS" and crs_name == "EPSG:4326")
        and crs_name
        not in (
            "urn:ogc:def:crs:OGC:1.3:CRS84",
            "urn:ogc:def:crs:OGC::CRS84",
            "urn:ogc:def:crs:EPSG::4326",
            "urn:ogc:def:crs:CRS::84",
        )
    ):
        raise ValueError("Returned coordinate reference needs review.")
    rows = doc.get("features")
    if doc.get("type") != "FeatureCollection" or not isinstance(rows, list) or len(rows) > count:
        raise ValueError("Unexpected or oversized feature inventory.")
    for row in rows:
        if row.get("type") != "Feature" or not isinstance(row.get("properties"), dict):
            raise ValueError("Unexpected feature schema.")
        g = row.get("geometry") or {}
        depth = {
            "Point": 0,
            "MultiPoint": 1,
            "LineString": 1,
            "MultiLineString": 2,
            "Polygon": 2,
            "MultiPolygon": 3,
        }.get(g.get("type"))
        if depth is None:
            raise ValueError("Unsupported or missing feature geometry.")
        coords = g.get("coordinates")
        pts = [coords]
        for _ in range(depth):
            pts = [point for part in pts for point in part]
        if not pts or any(
            not isinstance(a, list)
            or len(a) < 2
            or not all(type(v) in (float, int) and math.isfinite(v) for v in a[:2])
            or abs(a[0]) > 180
            or abs(a[1]) > 90
            for a in pts
        ):
            raise ValueError("Invalid geographic coordinates.")
        xs, ys = zip(*[a[:2] for a in pts])
        if (
            max(xs) < bounds[0] - 1e-7
            or min(xs) > bounds[2] + 1e-7
            or max(ys) < bounds[1] - 1e-7
            or min(ys) > bounds[3] + 1e-7
        ):
            raise ValueError("Service returned features outside the approved bounds.")
    return raw, rows


def obtain(r, bounds, sample, cancel):
    if r["protocol"] == "WMS":
        if not re.fullmatch(r"[\w.:-]{1,200}", r["layer"]):
            raise ValueError("Unsupported map layer identifier.")
        side = 128 if sample else 512
        raw = fetch(
            r["endpoint"],
            dict(
                service="WMS",
                version="1.1.1",
                request="GetMap",
                layers=r["layer"],
                styles="",
                srs="EPSG:4326",
                bbox=area(bounds),
                width=side,
                height=side,
                format="image/png",
                transparent="TRUE",
            ),
            cancel,
        )
        if (
            not raw.startswith(b"\x89PNG\r\n\x1a\n")
            or raw[12:16] != b"IHDR"
            or tuple(int.from_bytes(raw[i : i + 4], "big") for i in (16, 20)) != (side, side)
        ):
            raise ValueError("Unexpected map portrayal.")
        from osgeo import gdal
        import uuid

        name = "/vsimem/groundsurf-map-" + uuid.uuid4().hex + ".png"
        try:
            gdal.FileFromMemBuffer(name, raw)
            raster = gdal.OpenEx(name, allowed_drivers=["PNG"])
            if raster is None:
                raise ValueError("Invalid published map image.")
            pixels = raster.ReadAsArray()
            if pixels is None or all(
                b.min() == b.max() for b in (pixels if pixels.ndim == 3 else [pixels])
            ):
                raise ValueError("The map is uniform; geological coverage remains uncertain.")
            if raster.RasterCount == 4 and pixels[3].max() == 0:
                raise ValueError("The map is transparent; geological coverage remains uncertain.")
            raster = None
        finally:
            gdal.Unlink(name)
        return raw, dict(kind="map", fields=[], count=None)
    from . import dov_profiles

    dov = dov_profiles.kind(r)
    raw, rows = read_records(
        r, bounds, 3 if sample else dov_profiles.MAX_RECORDS if dov else 100, cancel
    )
    if not rows:
        raise ValueError("No sample records returned here. Coverage remains uncertain.")
    if dov and not sample:
        return dov_profiles.enrich(r, raw, rows, cancel)
    fields = sorted({k for row in rows for k in row["properties"]})[:100]
    return raw, dict(kind="features", fields=fields, count=len(rows), limited=True)


def save_evidence(folder, r, bounds, raw, assessment):
    folder = Path(folder)
    name = "research.png" if assessment["kind"] == "map" else "research.geojson"
    (folder / name).write_bytes(raw)
    info = dict(
        schema="groundsurf-research/1",
        resource=r,
        bounds=list(bounds),
        crs="OGC:CRS84",
        vertical_reference=None,
        units=None,
        acquired=now(),
        member=name,
        sha256=hashlib.sha256(raw).hexdigest(),
        assessment=assessment,
        limitations=(
            "DOV published source descriptions or CPT measurements; bounded acquisition. "
            "Original XML and WFS retained in the feature collection. No geological interpretation."
            if assessment.get("evidence_type")
            else "Bounded sample or map portrayal. Geological meanings and vertical references require review."
        ),
    )
    (folder / "research.json").write_text(json.dumps(info, allow_nan=False), encoding="utf8")
