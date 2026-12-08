"""Bounded passive scientific result exchange, independent of QGIS UI.

Only a versioned JSON envelope is accepted. No embedded paths, executable
members, remote URLs, or general-purpose Processing operations are evaluated.
The checksum detects corruption, not publisher authenticity.
"""
import hashlib
import json
import math
import re
from pathlib import Path

FORMAT = "groundsurf-scientific-return/1"
LIMIT = 16 * 1024**2
HEX = re.compile(r"[a-f0-9]{64}\Z")
CRS = re.compile(r"EPSG:[0-9]{4,5}\Z")
SECTION_FIELDS = ("length_m", "corridor_m")
BODY_FIELDS = ("patch", "area_m2", "thick_min", "thick_max", "thick_mean", "volume_m3")
BODY_UNITS = {"area_m2": "m²", "thick_min": "m", "thick_max": "m", "thick_mean": "m",
              "volume_m3": "m³"}


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON member.")
        result[key] = value
    return result


def _constant(_):
    raise ValueError("Non-finite JSON value.")


def _json(raw):
    try:
        return json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=_constant)
    except (TypeError, RecursionError, UnicodeError) as exc:
        raise ValueError("Invalid scientific return JSON.") from exc


def _text(value, limit=240):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ValueError("Invalid scientific text or identity.")
    return value


def _number(value, lower=0, upper=1e24):
    if (type(value) not in (int, float) or not lower <= value <= upper
            or not math.isfinite(value)):
        raise ValueError("Invalid numerical scientific value.")
    return value


def _hash(value):
    if not isinstance(value, str) or not HEX.fullmatch(value):
        raise ValueError("Missing or invalid source/result checksum.")
    return value


def _point(value):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("Only original 2D XY coordinates are supported.")
    return [_number(v, -1e8, 1e8) for v in value]


def _near(a, b):
    return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-6)


def _cross(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def _polygon_area(ring):
    if not isinstance(ring, list) or not 4 <= len(ring) <= 33:
        raise ValueError("Invalid bounded polygon vertex inventory.")
    points = [_point(p) for p in ring]
    if points[0] != points[-1] or len({tuple(p) for p in points[:-1]}) != len(points)-1:
        raise ValueError("Polygon is not closed or contains repeated vertices.")
    if any(_cross(points[i-1], points[i], points[i+1]) < -1e-7
           for i in range(len(points)-1)):
        raise ValueError("Only convex bounded reference patches are supported.")
    area = sum(_cross(points[0], points[i], points[i+1])/2
               for i in range(1, len(points)-2))
    if area <= 0:
        raise ValueError("Degenerate or reversed reference polygon.")
    return area


def _feature(value):
    if (not isinstance(value, dict) or set(value) != {"type", "geometry", "properties"}
            or value["type"] != "Feature"):
        raise ValueError("Unexpected result feature.")
    geom, prop = value["geometry"], value["properties"]
    if not isinstance(geom, dict) or set(geom) != {"type", "coordinates"} or not isinstance(prop, dict):
        raise ValueError("Invalid geometry or property inventory.")
    return geom, prop


def decode(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= LIMIT:
        raise ValueError("Scientific return exceeds the 16 MiB limit.")
    outer = _json(raw)
    if (not isinstance(outer, dict) or set(outer) != {"format", "sha256", "payload"}
            or outer["format"] != FORMAT or not isinstance(outer["payload"], str)):
        raise ValueError("Unsupported scientific return protocol.")
    digest = _hash(outer["sha256"])
    if hashlib.sha256(outer["payload"].encode("utf-8")).hexdigest() != digest:
        raise ValueError("Scientific return checksum mismatch.")
    result = _json(outer["payload"])
    expected = {"format", "studioVersion", "projectId", "projectName", "investigationId",
                "sourceSha256", "objectId", "name", "kind", "classification", "crs",
                "verticalDatum", "method", "units", "limitations", "provenance", "features"}
    if not isinstance(result, dict) or set(result) != expected or result["format"] != FORMAT:
        raise ValueError("Unexpected scientific result schema.")
    for key in ("studioVersion", "projectId", "projectName", "objectId", "name"):
        _text(result[key])
    if result["investigationId"] is not None:
        _text(result["investigationId"])
    _hash(result["sourceSha256"])
    if not isinstance(result["crs"], str) or not CRS.fullmatch(result["crs"]):
        raise ValueError("A projected EPSG CRS must be explicitly declared.")
    limitations = result["limitations"]
    if not isinstance(limitations, list) or not 1 <= len(limitations) <= 12:
        raise ValueError("Scientific limitations must be recorded.")
    for item in limitations:
        _text(item, 1000)
    provenance, features = result["provenance"], result["features"]
    if not isinstance(provenance, dict) or not isinstance(features, list):
        raise ValueError("Invalid scientific provenance or features.")
    if result["kind"] == "section-line":
        if (result["classification"] != "interpretation" or result["verticalDatum"] is not None
                or result["method"] != "user-defined-plan-polyline/1"
                or result["units"] != {"length_m": "m", "corridor_m": "m"}
                or provenance != {"coordinatesVerified": True, "sourceCrs": result["crs"]}
                or len(features) != 1):
            raise ValueError("Unexpected section metadata.")
        geom, prop = _feature(features[0])
        coords = geom["coordinates"]
        if (geom["type"] != "LineString" or set(prop) != set(SECTION_FIELDS)
                or not isinstance(coords, list) or not 2 <= len(coords) <= 100):
            raise ValueError("Invalid section line.")
        points = [_point(p) for p in coords]
        lengths = [math.hypot(b[0]-a[0], b[1]-a[1]) for a, b in zip(points, points[1:])]
        if not all(v > 0 for v in lengths) or not _near(sum(lengths), _number(prop["length_m"])):
            raise ValueError("Section analytical length disagrees with geometry.")
        _number(prop["corridor_m"], 0, 1e7)
    elif result["kind"] == "body-thickness":
        if (result["classification"] != "calculated-geometry"
                or result["method"] != "bounded-affine-reference-body/1"
                or result["units"] != BODY_UNITS or not 1 <= len(features) <= 10000):
            raise ValueError("Unexpected geological body metadata.")
        _text(result["verticalDatum"])
        if (provenance.get("projectId") != result["projectId"]
                or provenance.get("sourceSha256") != result["sourceSha256"]
                or provenance.get("crs") != result["crs"]
                or provenance.get("verticalDatum") != result["verticalDatum"]):
            raise ValueError("Inconsistent model source or reference.")
        _hash(provenance.get("sourceModelSha256"))
        for key in ("frameworkRevision", "interpreter", "rationale"):
            _text(provenance.get(key), 1200)
        unit = provenance.get("unit")
        if not isinstance(unit, dict) or unit.get("id") != result["objectId"] or unit.get("name") != result["name"]:
            raise ValueError("Mismatched model unit.")
        _text(unit.get("top"))
        _text(unit.get("base"))
        horizon_revisions = provenance.get("horizonRevisions")
        if not isinstance(horizon_revisions, list) or not 2 <= len(horizon_revisions) <= 36:
            raise ValueError("Missing model horizon dependencies.")
        names = set()
        for h in horizon_revisions:
            if not isinstance(h, dict) or set(h) != {"name", "sha256"}:
                raise ValueError("Invalid horizon revision.")
            names.add(_text(h["name"]))
            _hash(h["sha256"])
        if not {unit["top"], unit["base"]}.issubset(names):
            raise ValueError("Missing upper or lower horizon revision.")
        total_area, total_volume, minima, maxima = 0, 0, [], []
        for i, feature in enumerate(features, 1):
            geom, prop = _feature(feature)
            if (geom["type"] != "Polygon" or set(prop) != set(BODY_FIELDS)
                    or type(prop["patch"]) is not int or prop["patch"] != i
                    or not isinstance(geom["coordinates"], list) or len(geom["coordinates"]) != 1):
                raise ValueError("Unexpected bounded body patch.")
            area = _polygon_area(geom["coordinates"][0])
            actual = _number(prop["area_m2"])
            lo, mean, hi = (_number(prop[key]) for key in ("thick_min", "thick_mean", "thick_max"))
            volume = _number(prop["volume_m3"])
            if not (_near(area, actual) and lo <= mean+1e-7 and mean <= hi+1e-7
                    and volume > 0 and _near(actual*mean, volume)):
                raise ValueError("Patch thickness, area or volume is inconsistent.")
            total_area += actual
            total_volume += volume
            minima.append(lo)
            maxima.append(hi)
        for actual, key in ((total_area, "area_m2"), (total_volume, "volume_m3"),
                            (min(minima), "min_thickness_m"), (max(maxima), "max_thickness_m")):
            if not _near(actual, _number(provenance.get(key))):
                raise ValueError("Patch summaries disagree with originating model totals.")
    else:
        raise ValueError("Unsupported scientific result type.")
    return digest, result


def read(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.suffix.lower() != ".gsresult":
        raise ValueError("Select an original local .gsresult file.")
    with path.open("rb") as stream:
        raw = stream.read(LIMIT+1)
    digest, result = decode(raw)
    return raw, digest, result


def summary(result):
    features = result["features"]
    if result["kind"] == "section-line":
        detail = f"Plan length: {features[0]['properties']['length_m']:.3f} m"
    else:
        p = result["provenance"]
        detail = (f"{len(features)} bounded patches · area {p['area_m2']:.3f} m² · "
                  f"volume {p['volume_m3']:.3f} m³\n"
                  f"Vertical thickness {p['min_thickness_m']:.3f}–{p['max_thickness_m']:.3f} m")
    return (f"{result['name']} · {result['classification']}\n"
            f"Studio project: {result['projectName']}\n"
            f"Horizontal: {result['crs']} · metres\n"
            f"Vertical: {result['verticalDatum'] or 'not applicable to plan geometry'}\n"
            + detail + "\n\n" + "\n".join(result["limitations"]))
