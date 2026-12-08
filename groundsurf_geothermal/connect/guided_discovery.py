"""Data-first discovery; the chosen categories are not inferred by AI."""

from .resource_research import search_resources, DOV, PGI, resource, regional_candidate
from . import dov_profiles

DATA_TYPES = (
    ("boreholes", "Boreholes", "borehole"),
    ("geology", "Geological maps", "geological map"),
    ("terrain", "Terrain (DTM)", "digital terrain model"),
    ("imagery", "Aerial imagery", "orthophoto"),
    ("groundwater", "Groundwater", "groundwater"),
    ("cpt", "CPT / soundings", "cone penetration"),
    ("geophysics", "Geophysical data", "geophysics"),
)
DEFAULT_ROLES = frozenset({"boreholes", "terrain"})
TERMS = {
    "DE": {"boreholes": "Bohrungen", "geology": "geologische Karte", "terrain": "Geländemodell",
           "imagery": "Orthophoto", "groundwater": "Grundwasser", "cpt": "Drucksondierung",
           "geophysics": "Geophysik"},
    "BE": {
        "boreholes": "boringen",
        "geology": "geologische kaart",
        "terrain": "hoogtemodel",
        "groundwater": "grondwater",
        "cpt": "sonderingen",
        "imagery": "orthofoto",
    },
    "PL": {
        "boreholes": "otwory wiertnicze",
        "geology": "mapa geologiczna",
        "terrain": "numeryczny model terenu",
        "groundwater": "wody podziemne",
        "imagery": "ortofotomapa",
    },
}


def ordered_roles(roles):
    roles = set(roles)
    return [role for role, _, _ in DATA_TYPES if role in roles]


def label(role):
    return next(name for key, name, _ in DATA_TYPES if role == key)


def query_plan(roles, bounds):
    from .discovery_context import context, terms
    resolved = context(bounds)
    x, y = bounds[:2]
    country = (
        "BE" if 2.4 < x < 6 and 50.65 < y < 51.55 else "PL" if 14 < x < 24.3 and 49 < y < 55 else
        "DE" if 9 < x < 13.8 and 47.3 < y < 50.5 else ""
    )
    if resolved is not None:
        country = next((code for code in resolved[0] if code in TERMS), "")
    return [
        (key, TERMS.get(country, {}).get(key, terms(key, bounds)[0]))
        for key, _, term in DATA_TYPES if key in roles
    ]


def needs_discovery(roles, bounds, automatic_pair, borehole_available):
    """Unknown coverage is not absence; retain established deterministic routes."""
    established = set()
    if automatic_pair:
        established.update(("terrain", "imagery"))
    if borehole_available:
        established.add("boreholes")
    return set(roles) - established


def search_selected(plan, bounds, cancel, search=search_resources):
    """One bounded catalogue query per requested type; preserve category labels."""
    allowed = set(ordered_roles(key for key, _ in plan))
    if len(plan) > len(DATA_TYPES) + 1 or any(key not in allowed for key, _ in plan):
        raise ValueError("Unexpected scientific search plan.")
    groups = {key: {"rows": [], "notes": []} for key, _ in plan}
    for role, term in plan:
        if cancel():
            raise InterruptedError("Search cancelled.")
        group = groups[role]
        try:
            rows, status = search(bounds, term, cancel)
            if 2.4 < bounds[0] < 6 and 50.65 < bounds[1] < 51.55:
                if role in ("boreholes", "cpt"):
                    lith = role == "boreholes"
                    rows = [
                        resource(
                            (
                                "DOV · published lithological descriptions (boringen)"
                                if lith
                                else "DOV · CPT measurement series (sonderingen)"
                            ),
                            "Databank Ondergrond Vlaanderen",
                            dov_profiles.LITH if lith else dov_profiles.CPT,
                            "WFS",
                            dov_profiles.TERMS,
                            dov_profiles.LITH_LAYER if lith else dov_profiles.CPT_LAYER,
                            "BE",
                        )
                    ] + [r for r in rows if r["endpoint"] != DOV]
            # Known regional seeds are not evidence of terrain or aerial imagery.
            if role in ("terrain", "imagery", "geophysics"):
                rows = [
                    r for r in rows if r["endpoint"] not in (DOV, PGI, "https://ogcapi.pgi.gov.pl")
                ]
            for r in rows:
                if not regional_candidate(r, bounds):
                    continue
                if r["endpoint"] == DOV and role != "boreholes" and not r["layer"]:
                    r = dict(r, title="DOV · public geodata")
                if not any(
                    (old["endpoint"], old["layer"]) == (r["endpoint"], r["layer"])
                    for old in group["rows"]
                ):
                    group["rows"].append(r)
            group["rows"] = group["rows"][:8]
            group["notes"].append(status)
        except InterruptedError:
            raise
        except (ValueError, OSError, RuntimeError, TypeError, KeyError) as exc:
            group["notes"].append("Search incomplete: " + str(exc)[:200])
    return groups
