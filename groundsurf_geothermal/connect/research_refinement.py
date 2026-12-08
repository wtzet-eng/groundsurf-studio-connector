"""One additional bounded search after inspecting scientific samples.

Field names are hints, never proof of measurements. Only a closed summary
crosses the AI boundary; network requests still use reviewed catalogue tools.
"""

import json
import re

from .guided_discovery import label, search_selected
from .research_review import shortlist
from .inference import search_terms

ALTERNATIVES = {
    "boreholes": "borehole lithological logs",
    "cpt": "cone penetration measurements",
    "groundwater": "groundwater monitoring observations",
    "terrain": "digital terrain elevation",
    "imagery": "orthophoto raster",
    "geology": "geological units",
    "geophysics": "geophysical survey profiles",
}
REGIONAL = {
    "BE": {"boreholes": "lithologische beschrijvingen", "cpt": "sonderingen meetgegevens"},
    "PL": {
        "boreholes": "profile litologiczne",
        "groundwater": "monitoring wód podziemnych",
        "terrain": "numeryczny model wysokościowy",
    },
}
# Exact normalized labels only; no original provider text enters the prompt.
INTERVAL_FIELDS = {
    "from",
    "to",
    "from_m",
    "to_m",
    "depth_from",
    "depth_to",
    "top_depth",
    "base_depth",
    "lithology",
    "description",
    "interval",
    "van",
    "tot",
    "beschrijving",
    "litologia",
    "warstwa",
}
MEASURE_FIELDS = {
    "qc",
    "fs",
    "u",
    "cone_resistance",
    "sleeve_friction",
    "pore_pressure",
    "water_level",
    "water_depth",
    "measurement_date",
    "groundwater_level",
}


def gap_summary(role, results):
    if role not in ALTERNATIVES or len(results) > 3:
        raise ValueError("Unexpected research scope.")
    sampled = [r for r in results if r["status"] == "sampled"]
    features = [r for r in sampled if r["sample"].get("kind") == "features"]
    maps = [r for r in sampled if r["sample"].get("kind") == "map"]
    fields = {
        f.casefold().replace(" ", "_")
        for row in features
        for f in row["sample"].get("fields", [])[:100]
        if isinstance(f, str) and len(f) <= 100
    }
    if not sampled:
        gap = "no_local_sample"
    elif role in ("terrain", "imagery"):
        gap = "numerical_or_raster_source_not_verified"
    elif role == "boreholes":
        gap = "structured_intervals_not_verified"
    elif role in ("cpt", "groundwater"):
        gap = "measurement_series_not_verified"
    elif role == "geophysics":
        gap = "original_measurements_not_verified"
    else:
        gap = "none" if sampled else "no_local_sample"
    return dict(
        category=role,
        gap=gap,
        sampled=len(sampled),
        feature_samples=len(features),
        map_samples=len(maps),
        interval_field_hints=bool(fields & INTERVAL_FIELDS),
        measurement_field_hints=bool(fields & MEASURE_FIELDS),
    )


def alternative(role, bounds):
    x, y = bounds[:2]
    region = (
        "BE" if 2.4 < x < 6 and 50.65 < y < 51.55 else "PL" if 14 < x < 24.3 and 49 < y < 55 else ""
    )
    from .discovery_context import hints, terms
    if not region and any(h[2] in ("es", "pt") for h in hints(bounds)):
        return terms(role, bounds)[1]
    return REGIONAL.get(region, {}).get(role, ALTERNATIVES[role])


def prompt(role, summary):
    if role != summary["category"]:
        raise ValueError("Research category changed.")
    return (
        f"Suggest one alternative scientific catalogue search phrase for {label(role)}. "
        "The following closed diagnostic summary is not geological validation. "
        "Seek original measurements or documents rather than locations or rendered maps "
        "when appropriate. Return search words only. " + json.dumps(summary, sort_keys=True)
    )


def normalized(term):
    return " ".join(re.findall(r"[^\W\d_][\w-]{1,30}", term.casefold())[:8])


def next_phrase(role, bounds, original, proposed=None):
    if proposed is not None:
        # Revalidate at the execution boundary, including provider test doubles.
        proposed = search_terms([dict(name="search_resources", arguments={"terms": proposed})])
    for term in (proposed, alternative(role, bounds)):
        if term and normalized(term) and normalized(term) != normalized(original):
            return term
    return None


def follow_up(role, phrase, bounds, previous, cancel, search=search_selected):
    """Exactly one catalogue search; new service/layer identities only."""
    if role not in ALTERNATIVES or len(previous) > 8:
        raise ValueError("Unexpected follow-up scope.")
    search_terms([dict(name="search_resources", arguments={"terms": phrase})])
    if cancel():
        raise InterruptedError("Search cancelled.")
    group = search([(role, phrase)], bounds, cancel)[role]
    seen = {(r["endpoint"], r["layer"]) for r in previous}
    rows = [r for r in group["rows"] if (r["endpoint"], r["layer"]) not in seen]
    return shortlist(rows, phrase), group["notes"]
