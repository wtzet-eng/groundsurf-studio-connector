"""Conservative geographic *search hints*, not country boundary or coverage data.

Use modest, deliberately overlapping mainland search windows. Never assert a
parcel is in a particular jurisdiction, or infer scientific coverage from
these rectangles. A local service sample still needs human review.
"""
import re
import math
import unicodedata
from functools import lru_cache
from pathlib import Path

# Regions may overlap, especially along borders; the list is not exhaustive.
REGIONS = (
    ("ES", "Spain", "es", (-10, 35, 5, 44.5)),
    ("ES", "Spain", "es", (-19, 27, -13, 30)),
    ("MX", "Mexico", "es", (-119, 14, -86, 33)),
    ("CL", "Chile", "es", (-77, -57, -66, -17)),
    ("AR", "Argentina", "es", (-74, -56, -53, -21)),
    ("CO", "Colombia", "es", (-80, -5, -66, 14)),
    ("PE", "Peru", "es", (-82, -19, -68, 0)),
    ("EC", "Ecuador", "es", (-82, -5.5, -74, 2)),
    ("BO", "Bolivia", "es", (-70, -23.5, -57, -9)),
    ("UY", "Uruguay", "es", (-59, -35.5, -52.5, -29)),
    ("PY", "Paraguay", "es", (-63, -28, -54, -19)),
    ("VE", "Venezuela", "es", (-74, 0, -59, 13)),
    ("CA", "Canada", "en", (-142, 41, -51, 84)),
    ("US", "United States", "en", (-126, 24, -66, 50)),
    ("US", "United States", "en", (-180, 51, -129, 72)),
    ("US", "United States", "en", (-161, 18, -154, 23)),
    ("IE", "Ireland", "en", (-11, 51, -5, 56)),
    ("GB", "United Kingdom", "en", (-9, 49, 2.5, 61)),
    ("AU", "Australia", "en", (112, -44, 154, -10)),
    ("NZ", "New Zealand", "en", (166, -48, 179, -33)),
    ("PT", "Portugal", "pt", (-10, 36, -6, 43)),
    ("BR", "Brazil", "pt", (-74, -34, -34, 6)),
)

# Each pair is an ordinary search term, then an evidence-oriented alternative.
EN = {
    "boreholes": ("borehole", "lithology"),
    "geology": ("geological map", "bedrock geology"),
    "terrain": ("digital terrain model", "elevation"),
    "imagery": ("orthophoto", "aerial imagery"),
    "groundwater": ("groundwater", "groundwater monitoring"),
    "cpt": ("cone penetration", "CPT"),
    "geophysics": ("geophysics", "geophysical survey"),
}
ES = {
    "boreholes": ("sondeos", "litología"),
    "geology": ("mapa geológico", "cartografía geológica"),
    "terrain": ("modelo digital terreno", "elevación"),
    "imagery": ("ortofoto", "fotografía aérea"),
    "groundwater": ("aguas subterráneas", "piezometría"),
    "cpt": ("penetración cono", "penetrómetro"),
    "geophysics": ("geofísica", "sísmica"),
}
PT = {
    "boreholes": ("sondagens", "litologia"),
    "geology": ("mapa geológico", "geologia"),
    "terrain": ("modelo digital terreno", "elevação"),
    "imagery": ("ortofoto", "imagem aérea"),
    "groundwater": ("águas subterrâneas", "piezometria"),
    "cpt": ("ensaio penetração", "CPT"),
    "geophysics": ("geofísica", "sísmica"),
}
# Terminology varies between countries. Do not equate mineral exploration
# drillholes, water wells, CPT soundings and stratigraphic logs.
LOCAL_BOREHOLES = {"CL": ("sondajes", "sondeos"),
                   "AR": ("perforaciones", "sondeos"),
                   "MX": ("sondeos", "perforaciones"),
                   "CO": ("perforaciones", "pozos"),
                   "PE": ("sondajes", "perforaciones")}


def overlaps(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _valid_local(bounds):
    return (len(bounds) == 4 and all(type(v) in (float, int) and math.isfinite(v) for v in bounds)
            and -180 <= bounds[0] < bounds[2] <= 180 and -90 <= bounds[1] < bounds[3] <= 90
            and bounds[2]-bounds[0] <= 4 and bounds[3]-bounds[1] <= 4)


def world_map():
    """Only use the world map distributed with the local QGIS installation."""
    paths = []
    try:
        from qgis.core import QgsApplication
        paths.append(Path(QgsApplication.pkgDataPath()) / "resources/data/world_map.gpkg")
    except (ImportError, RuntimeError):
        pass
    paths.append(Path("/usr/share/qgis/resources/data/world_map.gpkg"))
    for path in paths:
        if path.is_absolute() and path.is_file():
            return path
    return None


@lru_cache(maxsize=64)
def _local_context(bounds):
    """Read-only GDAL lookup; use the generalized country polygons for hints."""
    try:
        from osgeo import ogr
        path = world_map()
        if path is None:
            return None
        db = ogr.Open(str(path), 0)
        if db is None:
            return None
        countries = db.GetLayerByName("countries")
        if countries is None or countries.GetSpatialRef().GetAuthorityCode(None) != "4326":
            return None
        x1, y1, x2, y2 = bounds
        box = ogr.CreateGeometryFromWkt(
            f"POLYGON (({x1} {y1},{x2} {y1},{x2} {y2},{x1} {y2},{x1} {y1}))")
        countries.SetSpatialFilterRect(*bounds)
        codes = set()
        for row in countries:
            geom = row.GetGeometryRef()
            code = row.GetField("iso_a2")
            if geom is not None and geom.Intersects(box) and isinstance(code, str) and re.fullmatch(r"[A-Z]{2}", code):
                codes.add(code)
        regions = []
        # A province is a broad research term, never a site location.
        # Avoid choosing a single one when the study area straddles a border.
        if len(codes) == 1:
            layer = db.GetLayerByName("states_provinces")
            if layer is not None:
                layer.SetSpatialFilterRect(*bounds)
                for row in layer:
                    geom = row.GetGeometryRef()
                    name = row.GetField("name")
                    if (row.GetField("iso_a2") in codes and geom is not None
                            and geom.Intersects(box) and isinstance(name, str)
                            and 0 < len(name) <= 100):
                        regions.append(name)
        return tuple(sorted(codes)), tuple(sorted(set(regions)))
    except (ImportError, OSError, RuntimeError, TypeError, ValueError, AttributeError):
        return None


def context(bounds):
    return _local_context(tuple(bounds)) if _valid_local(bounds) else None


def hints(bounds):
    if not _valid_local(bounds):
        return []
    found = context(bounds)
    out = []
    for code, name, lang, box in REGIONS:
        matched = code in found[0] if found is not None else overlaps(bounds, box)
        if matched and code not in {r[0] for r in out}:
            out.append((code, name, lang))
    return out


def place_terms(bounds):
    """Country name, with optional single broad province; not exact coordinates."""
    regions = hints(bounds)
    if len(regions) != 1:
        return ""
    found = context(bounds)
    return regions[0][1] + (" " + found[1][0] if found is not None and len(found[1]) == 1 else "")

def terms(role, bounds):
    if role not in EN:
        raise ValueError("Unsupported scientific data category.")
    regions = hints(bounds)
    langs = {r[2] for r in regions}
    if "es" in langs:
        base = ES[role]
        local = [LOCAL_BOREHOLES[r[0]] for r in regions if r[0] in LOCAL_BOREHOLES]
        if role == "boreholes" and local:
            base = (local[0][0], ES[role][1], local[0][1])
    elif "pt" in langs:
        base = PT[role]
    else:
        base = EN[role]
    # Give a different-language search a chance before a third local synonym.
    return tuple(dict.fromkeys((*base[:2], EN[role][0], *base[2:], EN[role][1])))


def folded(text):
    return "".join(c for c in unicodedata.normalize("NFKD", str(text).casefold())
                   if not unicodedata.combining(c))


def tokens(text):
    return set(re.findall(r"[^\W\d_][\w-]{1,30}", folded(text), re.UNICODE))


# Matched concepts improve multilingual lexical ranking only. They are NOT
# evidence that geological data or measurements are present.
CONCEPTS = (
    {"borehole", "boreholes", "boring", "borings", "drillhole", "drillholes", "sondeo", "sondeos",
     "sondaje", "sondajes", "sondagem", "sondagens", "perforacion", "perforaciones",
     "bohrungen", "boringen", "otwory", "wiertnicze"},
    {"lithology", "lithological", "litologia", "litologico", "litologicos",
     "litologicas", "lithologische", "litologiczne"},
    {"geology", "geological", "geologic", "geologia", "geologico", "geologica",
     "geologicos", "geologicas", "geologische"},
    {"groundwater", "subterranea", "subterraneas", "subterraneos", "grundwasser"},
    {"orthophoto", "orthophotos", "ortofoto", "ortofotos", "orthofoto"},
    {"terrain", "terreno", "elevation", "elevacion", "elevacao"},
    {"geophysics", "geophysical", "geofisica", "geofisico", "geofisicos"},
)


def lexical_score(text, query):
    wanted, actual = tokens(query), tokens(text)
    score = 2 * len(wanted & actual)
    score += sum(bool(wanted & concept) and bool(actual & concept)
                 and not bool(wanted & actual & concept) for concept in CONCEPTS)
    return score


def unrelated(text):
    # Exclude clearly different sounding categories, not vague geology.
    return bool(re.search(r"\b(?:radiosonde\w*|radiosonda\w*|radio-sondeo\w*|"
                          r"meteorolog\w*|opinion poll\w*|sondeo electoral\w*)\b",
                          folded(text)))
