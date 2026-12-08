"""Conservative field proposals and explicit review of logged geological intervals."""
import csv
import hashlib
import io
import math
import re
import unicodedata
from collections import defaultdict

from ..core import scientific_manifest as manifest
from ..core.contracts import canonical

VOCAB = {
    "hole": "hole_id|well_id|borehole_id|bhid|loca_id|sondeo|sondaje|bohrung|otwór|otwór_id|furo|sondagem",
    "top": "from|depth_from|top_depth|geol_top|desde|de|von|od|topo",
    "base": "to|depth_to|base_depth|geol_base|hasta|bis|do|até|base",
    "lithology": "lithology|lithological_description|description|geol_desc|litología|lithologie|beschreibung|litologia|opis",
    "stratigraphy": "formation|formation_code|stratigraphy|estratigrafía|stratigraphie|stratygrafia|estratigrafia",
    "easting": "easting|x|este|rechtswert|współrzędna_x|leste",
    "northing": "northing|y|norte|hochwert|współrzędna_y",
    "longitude": "longitude|longitud|längengrad|długość_geograficzna",
    "latitude": "latitude|latitud|breitengrad|szerokość_geograficzna",
    "crs": "crs|epsg|sistema_de_referencia|koordinatensystem|układ_odniesienia|src",
    "collar": "collar_elevation|cota_boca|ansatzhöhe|rzędna_otworu|cota_da_boca",
    "depth_reference": "depth_reference|referencia_de_profundidad|tiefenbezug|poziom_odniesienia|referência_de_profundidade",
    "groundwater": "water_level|nivel_freático|grundwasserstand|zwierciadło_wody|nível_freático",
    "cpt_tip": "qc|cone_resistance|resistencia_de_punta|spitzenwiderstand|opór_stożka|resistência_de_ponta",
    "cpt_sleeve": "fs|sleeve_friction|fricción_lateral|mantelreibung|tarcie_na_tulei|atrito_lateral",
    "density": "density|densidad|dichte|gęstość|densidade",
    "conductivity": "thermal_conductivity|conductividad_térmica|wärmeleitfähigkeit|przewodność_cieplna|condutividade_térmica",
    "unit": "unit|units|unidad|einheit|jednostka|unidade",
    "date": "date|fecha|datum_pomiaru|data_pomiaru|messdatum|data",
}
UNITS = {"m": 1.0, "ft": 0.3048, "cm": 0.01, "mm": 0.001}
REQUIRED = ("hole", "top", "base", "lithology")
FORMAT = "groundsurf.reviewed-intervals/1"


def normal(name):
    value = unicodedata.normalize("NFKD", name.casefold().replace("ł", "l"))
    return re.sub(r"[^a-z0-9]+", "_", "".join(c for c in value if not unicodedata.combining(c))).strip("_")


ALIASES = {normal(alias): role for role, words in VOCAB.items() for alias in words.split("|")}


def propose(fields):
    result = {}
    for field in fields:
        name = normal(field)
        stem, sep, suffix = name.rpartition("_")
        role = ALIASES.get(stem if sep and suffix in UNITS else name)
        if role:
            result[field] = role
    return result


def read(raw):
    if not 0 < len(raw) <= 1024 * 1024 or b"\x00" in raw:
        raise ValueError("Select a UTF-8 table up to 1 MiB.")
    stream = io.StringIO(raw.decode("utf-8-sig"), newline="")
    first = stream.readline(4097)
    if len(first) > 4096:
        raise ValueError("Header exceeds 4 KiB.")
    try:
        delim = csv.Sniffer().sniff(first, delimiters=",;\t").delimiter
        stream.seek(0)
        reader = csv.reader(stream, delimiter=delim, strict=True)
        headers = next(reader)
        if len(headers) > 128 or not all(h.strip() for h in headers) or len(set(headers)) != len(headers):
            raise ValueError("Empty, duplicate or excessive column names.")
        rows = []
        for row in reader:
            if not row:
                continue
            if len(rows) >= 5000 or len(row) != len(headers):
                raise ValueError("Table exceeds 5,000 records or has inconsistent column counts.")
            rows.append(row)
        if not rows:
            raise ValueError("Table contains no observations.")
    except (csv.Error, StopIteration) as exc:
        raise ValueError("Could not read the delimited table.") from exc
    return headers, rows, delim


def signature(headers, delim):
    return hashlib.sha256(canonical([headers, delim])).hexdigest()


def previous(data, source, schema):
    records = [r for r in manifest.current(data.science)
               if r["format"] == FORMAT and r["objectId"] not in data.science["archived"]
               and r["metadata"].get("source") == source]
    for record in reversed(records):
        if record["metadata"].get("schema") == schema:
            return record["metadata"], "Compatible reviewed schema; verify this file independently."
    return None, ("Source schema changed; review all mappings." if records else "First review for this source.")


def validate(headers, rows, mapping, unit):
    if set(mapping) != set(REQUIRED) or len(set(mapping.values())) != 4 or any(
            field not in headers for field in mapping.values()) or unit not in UNITS:
        raise ValueError("Four distinct source fields and an explicit depth unit are required.")
    for role in ("top", "base"):
        suffix = normal(mapping[role]).split("_")[-1]
        if suffix in {"in", "inches", "yd", "km", "feet", "inch"}:
            raise ValueError("Unsupported depth unit in source heading; review the original convention.")
        if suffix in UNITS and suffix != unit:
            raise ValueError("Selected unit conflicts with a depth column heading.")
    unit_columns = [i for i, h in enumerate(headers) if normal(h) in {"depth_unit", "depth_units", "unit", "units", "unidad", "einheit", "jednostka", "unidade"}]
    positions = [headers.index(mapping[k]) for k in REQUIRED]
    by_hole = defaultdict(list)
    result = []
    for index, row in enumerate(rows, 1):
        if any(row[i].strip().lower() != unit for i in unit_columns):
            raise ValueError(f"Depth unit differs or is missing at record {index}.")
        hole, top, base, lith = [row[i].strip() for i in positions]
        try:
            a, b = [float(v) * UNITS[unit] for v in (top, base)]
        except ValueError as exc:
            raise ValueError(f"Invalid depth at record {index}.") from exc
        if not hole or not lith or not (math.isfinite(a) and math.isfinite(b) and 0 <= a < b):
            raise ValueError(f"Missing identifier, lithology or invalid depth range at record {index}.")
        by_hole[hole].append((a, b, index))
        result.append(dict(sourceRecord=index, hole=hole, top_m=a, base_m=b, lithology=lith))
    gaps = 0
    for intervals in by_hole.values():
        end = None
        for a, b, index in sorted(intervals):
            if end is not None and a < end:
                raise ValueError(f"Overlapping or duplicate interval at record {index}.")
            gaps += int(end is not None and a > end)
            end = b
    return result, gaps


def retain(data, raw, filename, source, mapping, unit, reference):
    from copy import deepcopy
    if not all(isinstance(s, str) and 0 < len(s.strip()) <= 240 for s in (source, reference)):
        raise ValueError("Identify the source and downhole depth reference.")
    headers, rows, delim = read(raw)
    intervals, gaps = validate(headers, rows, mapping, unit)
    original = manifest.record(data.id, "QGIS Connector", source, hashlib.sha256(raw).hexdigest(),
                               "evidence", filename, "text/delimited", raw)
    meta = dict(source=source, schema=signature(headers, delim), mapping=mapping, depthUnit=unit,
                depthReference=reference, records=len(rows), gaps=gaps, rules="logged-intervals/1",
                classification="reviewed transcription", spatialReference="unverified")
    derived = manifest.record(data.id, "QGIS Connector", source, original["contentSha256"],
                              "result", filename + " · reviewed intervals", FORMAT, canonical(intervals),
                              dependencies=[dict(sha256=original["contentSha256"], role="Original table")],
                              metadata=meta)
    staged = deepcopy(data.science)
    manifest.add(staged, original)
    added = manifest.add(staged, derived)
    data.science = staged
    return added
