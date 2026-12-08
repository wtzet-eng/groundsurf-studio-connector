"""SGU soil sequences: bounded two-collection join, original observations retained."""

import datetime
import hashlib
import json
import math
import re
from urllib.parse import urlencode
from urllib.request import build_opener

from .inference import NoRedirect

SOURCE = "https://api.sgu.se/oppnadata/jordlagerfoljder/ogc/features/v1"
TERMS = "https://resource.sgu.se/dokument/produkter/jordlagerfoljder-beskrivning.pdf"
CREDIT = "Sveriges geologiska undersökning (SGU), Jordlagerföljder, CC0 1.0"
LIMIT = 500
MAX_PROFILES = 24


def supports(b):
    return (
        len(b) == 4
        and 11 <= b[0] < b[2] <= 24.2
        and 55.2 <= b[1] < b[3] <= 69.1
        and b[2] - b[0] <= 0.08
        and b[3] - b[1] <= 0.08
    )


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def collection(name, bounds):
    url = (
        SOURCE
        + "/collections/"
        + name
        + "/items?"
        + urlencode(dict(f="json", limit=LIMIT, bbox=",".join(map(str, bounds))))
    )
    with build_opener(NoRedirect()).open(url, timeout=20) as response:
        raw = response.read(4 * 1024**2 + 1)
    if len(raw) > 4 * 1024**2:
        raise ValueError("SGU response exceeds the size limit. Select a smaller area.")
    data = json.loads(raw)
    if (
        data.get("type") != "FeatureCollection"
        or not isinstance(data.get("features"), list)
        or data.get("crs", {}).get("properties", {}).get("name") != "urn:ogc:def:crs:EPSG::4326"
    ):
        raise ValueError("Unexpected SGU response or coordinate reference.")
    if data.get("numberMatched") != len(data["features"]) or data.get("numberReturned") != len(
        data["features"]
    ):
        raise ValueError("SGU search incomplete; select a smaller area to avoid partial logs.")
    if len(data["features"]) > LIMIT:
        raise ValueError("SGU record limit exceeded.")
    return data


def join(locations, layers, bounds):
    by_id = {}
    for f in layers["features"]:
        p = f.get("properties", {})
        ident = p.get("id")
        if isinstance(ident, str):
            by_id.setdefault(ident, []).append(f)
    seen, features, invalid, excluded = set(), [], 0, 0
    for f in locations["features"]:
        p = f.get("properties", {})
        ident = p.get("id")
        xy = f.get("geometry", {}).get("coordinates")
        # The product also contains exposures and excavations; don't call them boreholes.
        if p.get("objekt") not in (6, 7):
            excluded += 1
            continue
        if (
            not isinstance(ident, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", ident)
            or ident in seen
            or f.get("geometry", {}).get("type") != "Point"
            or not isinstance(xy, list)
            or len(xy) != 2
            or not all(map(number, xy))
            or not bounds[0] <= xy[0] <= bounds[2]
            or not bounds[1] <= xy[1] <= bounds[3]
            or not number(p.get("totdjup"))
            or not 0 < p["totdjup"] <= 10000
            or not number(p.get("e"))
            or not number(p.get("n"))
        ):
            invalid += 1
            continue
        seen.add(ident)
        rows = by_id.get(ident, [])
        intervals, previous = [], 0
        try:
            ordered = sorted(rows, key=lambda row: row["properties"]["djup_fran"])
            for row in ordered:
                r = row["properties"]
                top, bottom = r["djup_fran"], r["djup_till"]
                if (
                    row.get("geometry") != f.get("geometry")
                    or r.get("e") != p["e"]
                    or r.get("n") != p["n"]
                    or not number(top)
                    or not number(bottom)
                    or not 0 <= top < bottom
                ):
                    raise ValueError("Invalid interval or location mismatch.")
                original = r.get("org_benamn")
                # SGU soil sequence depth may precede unlabelled deeper sounding rows.
                # Preserve those in the source record, but do not model them as soil.
                if top >= p["totdjup"] and not original:
                    continue
                if not previous <= top < bottom <= p["totdjup"]:
                    raise ValueError("Interval exceeds observed soil sequence or overlaps.")
                previous = bottom
                # Null original labels stay null; don't replace unknown material with rock/soil.
                if not isinstance(original, str) or not original.strip():
                    continue
                if len(original) > 300:
                    raise ValueError("Long original description.")
                intervals.append(
                    dict(
                        from_m=top, to_m=bottom, unit=original, description=original, source_layer=r
                    )
                )
        except (KeyError, TypeError, ValueError):
            invalid += 1
            intervals = []
        original = dict(location=f, layers=rows)
        digest = hashlib.sha256(
            json.dumps(original, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        props = dict(
            borehole_id=ident,
            survey="SGU Jordlagerföljder (drilling/sounding)",
            source=SOURCE,
            native_crs="EPSG:3006",
            native_x_m=p["e"],
            native_y_m=p["n"],
            reported_length_m=p["totdjup"],
            reported_collar_m=p["h"] if number(p.get("h")) else None,
            vertical_datum=None,
            intervals=intervals,
            original_observation=original,
            source_sha256=digest,
            record_type="structured_profile" if intervals else "location_and_header",
        )
        features.append(dict(type="Feature", geometry=f["geometry"], properties=props))
    features.sort(key=lambda f: f["properties"]["borehole_id"])
    return dict(
        type="FeatureCollection",
        features=features[:MAX_PROFILES],
        groundsurf=dict(
            source=SOURCE,
            attribution=CREDIT,
            terms=TERMS,
            licence="CC0-1.0",
            retrieved_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            query_bounds_wgs84=bounds,
            invalid_records=invalid,
            limit_reached=len(features) > MAX_PROFILES,
            excluded_other_observations=excluded,
            limitations="Drilling/sounding observations only; original height datum unspecified.",
        ),
    )


def query(bounds, cancel=lambda: False):
    if not supports(bounds):
        raise ValueError("Choose a small area in the Swedish pilot.")
    if cancel():
        raise InterruptedError("SGU query cancelled.")
    loc = collection("lagerfoljdslokaler", bounds)
    if cancel():
        raise InterruptedError("SGU query cancelled.")
    layers = collection("lagerinformation", bounds)
    if cancel():
        raise InterruptedError("SGU query cancelled.")
    return join(loc, layers, bounds)
