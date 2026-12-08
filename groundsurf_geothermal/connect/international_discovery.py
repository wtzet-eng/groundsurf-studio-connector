"""Bounded public catalogue federation. Metadata leads are not observations."""
import re
import time
from urllib.parse import urlsplit, parse_qsl
from .discovery_context import hints, terms, lexical_score, unrelated, place_terms, tokens, folded
from .research_http import fetch, decode, endpoint, research_budget
from .resource_research import resource, clean, regional_candidate, explicitly_non_terrestrial, search_resources
from .guided_discovery import search_selected, ordered_roles
from .research_references import records

# These are catalogue entry points, not hardcoded geological datasets.
# Search each applicable catalogue for new publisher-defined resources.
CKAN = {
    "AU": ("https://data.gov.au/data/api/3/action/package_search", "https://data.gov.au/data/dataset/"),
    "IE": ("https://data.gov.ie/api/3/action/package_search", "https://data.gov.ie/dataset/"),
    "CA": ("https://open.canada.ca/data/api/3/action/package_search", "https://open.canada.ca/data/en/dataset/"),
    "CL": ("https://datos.gob.cl/api/3/action/package_search", "https://datos.gob.cl/dataset/"),
    "AR": ("https://datos.gob.ar/api/3/action/package_search", "https://datos.gob.ar/dataset/"),
}
SPAIN = "https://datos.gob.es/apidata/catalog/dataset/title/"
COLOMBIA = "https://api.us.socrata.com/api/catalog/v1"
SPAIN_TERMS = {"boreholes": "sondeos", "geology": "geolog", "terrain": "terreno",
               "imagery": "ortofoto", "groundwater": "subterr", "cpt": "penetr",
               "geophysics": "geof"}
MAX_REQUESTS = 16
MAX_SECONDS = 105
LOG_HINTS = {"lithology", "lithological", "interval", "intervals", "logs", "log",
             "litologia", "litologico", "litologicos", "litologicas",
             "perfil", "perfiles", "columna", "columnas", "registros"}


def safe_link(value):
    try:
        return endpoint(value).geturl()
    except (ValueError, TypeError, AttributeError):
        return ""


def service_link(value, fmt):
    """Recognise only existing supported protocol bases, never arbitrary URLs.

    Parameterised metadata links may contain credentials, filters or a
    specific layer. Strip only capabilities/query-format hints, never tokens.
    """
    if not isinstance(value, str) or len(value) > 1600:
        return None
    try:
        u = urlsplit(value)
        if u.fragment or u.username or u.password:
            return None
        query = parse_qsl(u.query, keep_blank_values=True, max_num_fields=6)
        for key, val in query:
            k, v = key.casefold(), val.casefold()
            if not ((k == "service" and v in ("wfs", "wms"))
                    or (k == "request" and v == "getcapabilities")
                    or (k == "version" and re.fullmatch(r"\d+\.\d+\.\d+", v))
                    or (k == "f" and v in ("json", "pjson"))):
                return None
        base = u._replace(query="").geturl()
        endpoint(base)
    except (ValueError, TypeError, AttributeError):
        return None
    kind = str(fmt or "").upper().strip()
    if re.search(r"/(?:MapServer|FeatureServer)(?:/\d+)?/?$", u.path, re.I):
        protocol = "ArcGIS"
    elif kind == "WFS" or re.search(r"/(?:WFS|WFSServer)/?$", u.path, re.I):
        protocol = "WFS"
    elif kind == "WMS" or re.search(r"/(?:WMS|WMSServer)/?$", u.path, re.I):
        protocol = "WMS"
    else:
        return None
    # Some advertised URLs use a different service parameter from the format.
    if any(k.casefold() == "service" and v.upper() != protocol for k, v in query):
        return None
    return base.rstrip("/"), protocol


def translated(value):
    if isinstance(value, str):
        return clean(value, 200)
    if isinstance(value, dict):
        return clean(value.get("_value", ""), 200)
    if isinstance(value, list):
        values = [v for v in value[:12] if isinstance(v, dict)]
        preferred = next((v for v in values if v.get("_lang") == "es"), None)
        return translated(preferred or (values[0] if values else ""))
    return ""


def lead(title, publisher, landing, formats, catalogue, licence="", version="", documents=(), relations=()):
    words = set(tokens(title))
    if words & {"locations", "collars", "ubicaciones", "localizaciones", "emplacements"}:
        hint = "Location index suggested by title"
    elif words & LOG_HINTS:
        hint = "Possible log or profile; inspect original records"
    else:
        hint = "Scientific content unverified"
    return dict(title=clean(title), publisher=clean(publisher), landing=safe_link(landing),
                formats=sorted({clean(f, 40) for f in formats if isinstance(f, str) and f})[:8],
                catalogue=catalogue, contentHint=hint, declaredLicence=clean(licence, 300),
                version=clean(version, 80), documents=list(dict.fromkeys(
                    link for url in documents if (link := safe_link(url))))[:3],
                relatedRecords=list(relations)[:3])


def extract_services(title, publisher, licence, entries, country):
    rows = []
    if not title or not publisher or unrelated(title) or explicitly_non_terrestrial(title):
        return rows
    for url, fmt in entries[:24]:
        pair = service_link(url, fmt)
        if pair:
            base, protocol = pair
            r = resource(title, publisher, base, protocol, licence, country=country)
            if r not in rows:
                rows.append(r)
    return rows[:6]


def national(code, role, phrase, cancel):
    rows, leads = [], []
    if code in CKAN:
        api, landing_base = CKAN[code]
        words = re.findall(r"[^\W\d_][\w-]{1,30}", phrase, re.UNICODE)[:8]
        if not words:
            raise ValueError("Missing catalogue search words.")
        doc = decode(fetch(api, {"q": " ".join(words), "rows": 6}, cancel, 4*1024**2))
        if doc.get("success") is not True:
            raise ValueError("Catalogue query unsuccessful.")
        items = doc.get("result", {}).get("results")
        if not isinstance(items, list):
            raise ValueError("Unexpected CKAN dataset response.")
        for item in items[:6]:
            if (not isinstance(item, dict) or item.get("private") is True
                    or item.get("state") not in (None, "active")):
                continue
            title = clean(item.get("title"))
            if (not title or unrelated(title) or explicitly_non_terrestrial(title)
                    or title.startswith("Categoría Geoespacial:")):
                continue
            org = item.get("organization") or {}
            publisher = clean(org.get("title") if isinstance(org, dict) else "") or "Unconfirmed catalogue publisher"
            licence = clean(item.get("license_title"), 500)
            entries = [(r.get("url"), r.get("format")) for r in (item.get("resources") or [])[:24]
                       if isinstance(r, dict)]
            slug = item.get("name") or item.get("id")
            landing = landing_base + slug if isinstance(slug, str) and re.fullmatch(r"[\w-]{1,180}", slug, re.ASCII) else ""
            rows.extend(extract_services(title, publisher, licence, entries, code))
            leads.append(lead(title, publisher, landing, [f for _, f in entries], code + " public catalogue",
                              licence, item.get("version"), [u for u, f in entries if "pdf" in clean(f).lower()]))
    elif code == "ES":
        doc = decode(fetch(SPAIN + SPAIN_TERMS[role] + ".json", {"_pageSize": 8}, cancel, 3*1024**2))
        items = doc.get("result", {}).get("items")
        if not isinstance(items, list):
            raise ValueError("Unexpected Spanish catalogue response.")
        for item in items[:8]:
            if not isinstance(item, dict):
                continue
            title = translated(item.get("title"))
            description = translated(item.get("description"))
            if not title or unrelated(title + " " + description) or explicitly_non_terrestrial(title):
                continue
            pub = translated(item.get("publisher")) or "Publisher identifier not confirmed"
            licence = translated(item.get("license"))
            dist = item.get("distribution", [])
            if isinstance(dist, dict):
                dist = [dist]
            if not isinstance(dist, list):
                continue
            entries = []
            for d in dist[:24]:
                if isinstance(d, dict):
                    fmt = d.get("format")
                    if isinstance(fmt, dict):
                        fmt = fmt.get("value", "")
                    entries.append((d.get("accessURL"), fmt))
            rows.extend(extract_services(title, pub, licence, entries, code))
            leads.append(lead(title, pub, item.get("_about"), [f for _, f in entries], "datos.gob.es", licence,
                              documents=[u for u, f in entries if "pdf" in clean(f).lower()]))
    elif code == "CO":
        doc = decode(fetch(COLOMBIA, {"domains": "www.datos.gov.co", "q": phrase, "limit": 6},
                           cancel, 2*1024**2))
        if not isinstance(doc.get("results"), list):
            raise ValueError("Unexpected Colombian catalogue response.")
        for item in doc["results"][:6]:
            if not isinstance(item, dict) or not isinstance(item.get("resource"), dict):
                continue
            r = item["resource"]
            title = clean(r.get("name"))
            if not title or unrelated(title) or explicitly_non_terrestrial(title):
                continue
            # Socrata's metadata and federated links are leads only here.
            publisher = clean(r.get("attribution")) or "Publisher not confirmed"
            identifier = r.get("id", "")
            landing = item.get("permalink") or item.get("link")
            if isinstance(identifier, str) and re.fullmatch(r"[a-z0-9]{4}-[a-z0-9]{4}", identifier):
                landing = "https://www.datos.gov.co/d/" + identifier
            leads.append(lead(title, publisher, landing, [r.get("type")], "datos.gov.co"))
    else:
        return [], []
    return rows[:12], leads[:8]


def available_catalogues(bounds):
    return [r for r in hints(bounds) if r[0] in CKAN or r[0] in ("ES", "CO")][:2]


def approval_text(plan, bounds):
    names = [name for _, name, _ in available_catalogues(bounds)]
    roles = ordered_roles(k for k, _ in plan)
    alternatives = "\n".join(f"{r}: {' / '.join(terms(r, bounds)[:3])}" for r in roles)
    return ("ArcGIS public catalogue; " + (", ".join(names) + " national catalogues; " if names else "")
            + "optional DataCite dataset references. "
            "ArcGIS receives the selected rectangle and scientific search terms. National catalogues "
            "and DataCite receive search terms, which may include broad country/province names, not exact coordinates. "
            "Up to 16 requests / 12 MiB across discovery; no linked files or services are acquired "
            "until a separate review. Geographic hints are approximate.\n"
            "Possible alternative terms:\n" + alternatives)


def scoped_search(plan, bounds, cancel):
    role = plan[0][0]
    return search_selected(plan, bounds, cancel,
                           lambda b, t, c: search_resources(b, t, c, scoped=role in
                               ("boreholes", "cpt", "groundwater", "geophysics")))


def federated(plan, bounds, cancel, search=scoped_search, catalogue=national,
              reference=records, clock=time.monotonic):
    roles = ordered_roles(k for k, _ in plan)
    if not roles or len(plan) > 8 or any(k not in roles for k, _ in plan):
        raise ValueError("Unexpected scientific discovery plan.")
    groups = {r: {"rows": [], "notes": [], "leads": [], "queries": []} for r in roles}
    start = clock()
    scoped = available_catalogues(bounds)
    attempts = 0

    def stopping():
        return cancel() or clock()-start >= MAX_SECONDS

    def add_rows(role, rows):
        g = groups[role]
        known = {(r["endpoint"], r["layer"], r["protocol"]) for r in g["rows"]}
        for r in rows:
            if (unrelated(r["title"]) or explicitly_non_terrestrial(r["title"])
                    or not regional_candidate(r, bounds)):
                continue
            if role == "boreholes" and re.search(r"\b(?:seabed|oceanos|batimetr|magnetotelur|reticulation)\w*\b",
                                                   folded(r["title"])):
                continue
            key = (r["endpoint"], r["layer"], r["protocol"])
            if key not in known and len(g["rows"]) < 48:
                known.add(key)
                g["rows"].append(r)
            elif r["country"]:
                # Preserve catalogue attribution when an ArcGIS result is duplicated.
                for i, old in enumerate(g["rows"]):
                    if (old["endpoint"], old["layer"], old["protocol"]) == key and not old["country"]:
                        g["rows"][i] = r
                        break

    def add_leads(role, leads):
        g = groups[role]
        seen = {(r["title"], r["landing"]) for r in g["leads"]}
        for r in leads:
            key = (r["title"], r["landing"])
            if key not in seen and len(g["leads"]) < 15:
                seen.add(key)
                g["leads"].append(r)

    with research_budget() as budget:
        def allowed():
            if cancel():
                raise InterruptedError("Research cancelled.")
            return (not stopping() and attempts < MAX_REQUESTS
                    and budget["requests"] < MAX_REQUESTS and budget["bytes"] < 12*1024**2)

        def attempt(role, provider, phrase, operation):
            nonlocal attempts
            g = groups[role]
            if not allowed():
                g["notes"].append("Discovery budget reached; some sources remain unchecked.")
                return None
            attempts += 1
            try:
                value = operation()
                g["queries"].append(dict(provider=provider, term=phrase, state="responded"))
                return value
            except InterruptedError:
                if cancel():
                    raise
                g["notes"].append(provider + " interrupted or timed out; results are incomplete.")
                g["queries"].append(dict(provider=provider, term=phrase, state="incomplete"))
            except (ValueError, OSError, TypeError, KeyError, RuntimeError) as exc:
                g["notes"].append(provider + " unavailable: " + clean(exc, 160))
                g["queries"].append(dict(provider=provider, term=phrase, state="incomplete"))
            return None

        def arc(role, phrase):
            result = attempt(role, "ArcGIS", phrase, lambda: search([(role, phrase)], bounds, stopping))
            if result is not None:
                add_rows(role, result[role]["rows"])
                groups[role]["notes"].extend(result[role]["notes"])
                if any("incomplete" in note.casefold() for note in result[role]["notes"]):
                    groups[role]["queries"][-1]["state"] = "incomplete"

        # First pass across every requested category, then one national
        # catalogue per category, then alternate terms. No starvation of
        # the user's other requested data types by one broad research task.
        primary = {role: next(p for r, p in plan if r == role) for role in roles}
        for role in roles:
            arc(role, primary[role])
        for role in roles:
            for code, name, _ in scoped:
                val = attempt(role, name + " catalogue", primary[role],
                              lambda: catalogue(code, role, primary[role], stopping))
                if val is not None:
                    rows, leads = val
                    add_rows(role, rows)
                    add_leads(role, leads)
                    groups[role]["notes"].append(
                        f"{name} catalogue: {len(rows)} supported service links, {len(leads)} metadata leads; coverage unverified.")
                # Use at most one national catalogue per category for a
                # multi-category request; two only for single category.
                if len(roles) > 1:
                    break
        for role in roles:
            alternatives = [t for t in terms(role, bounds) if t.casefold() != primary[role].casefold()]
            # Prefer a scientific-detail synonym, then a different language.
            for phrase in alternatives[:2 if len(roles) == 1 else 1]:
                arc(role, phrase)
            if len(roles) == 1 and place_terms(bounds) and not groups[role]["rows"]:
                country = hints(bounds)
                if len(country) == 1:
                    arc(role, primary[role] + " " + country[0][1])
        for role, phrase in plan:
            if phrase != primary[role] and not any(q["term"] == phrase for q in groups[role]["queries"]):
                arc(role, phrase)
        # One independent reference-catalogue query for an unresolved gap,
        # without requiring an AI provider. Broad place names only.
        if len(roles) == 1:
            role = roles[0]
            if role == "boreholes" or not groups[role]["rows"]:
                place = place_terms(bounds)
                phrase = (terms(role, bounds)[1] + " " + place) if place else primary[role]
                val = attempt(role, "DataCite", phrase, lambda: reference(phrase, stopping))
                if val is not None:
                    add_leads(role, [lead(v["title"], v["publisher"], v.get("landing"),
                                          ["DOI " + v["doi"]], "DataCite", v.get("licence"),
                                          v.get("version"), relations=v.get("relations", [])) for v in val])
        if cancel():
            raise InterruptedError("Research cancelled.")
        for role, g in groups.items():
            vocabulary = " ".join((primary[role], *terms(role, bounds)))
            # Rank compatible observation services ahead of rendered maps
            # for point/measurement data; rank text matches within each kind.
            local_words = tokens(place_terms(bounds))
            for _, country_name, _ in hints(bounds):
                local_words -= tokens(country_name)
            local_words -= {"region", "región", "regionale", "provincia", "province", "state", "de", "la", "of"}
            def named_place(title):
                return bool(local_words & tokens(title))
            def order(r):
                preferred = (r["protocol"] != "WMS") if role in ("boreholes", "groundwater", "cpt", "geophysics") else True
                log_hint = role == "boreholes" and bool(tokens(r["title"]) & LOG_HINTS)
                regional = r["country"] in {c[0] for c in scoped}
                return (-int(regional), -int(preferred), -int(log_hint), -int(named_place(r["title"])), -lexical_score(r["title"], vocabulary))
            g["rows"] = sorted(g["rows"], key=order)[:8]
            g["leads"] = sorted(g["leads"], key=lambda r: (
                -int(named_place(r["title"])), -lexical_score(r["title"], vocabulary)))[:5]
            # Count only explicit publisher relationships between returned DOI records.
            dois = {f[4:].lower() for r in g["leads"] for f in r["formats"] if f.startswith("DOI ")}
            related_versions = set()
            for item in g["leads"]:
                for relation in item.get("relatedRecords", []):
                    kind, _, doi = relation.partition(" · ")
                    if kind in {"IsVersionOf", "HasVersion", "IsNewVersionOf", "IsPreviousVersionOf"} and doi.lower() in dois:
                        related_versions.add(doi.lower())
            if related_versions:
                g["notes"].append("Publisher-linked dataset versions appear in this shortlist. Review the version before combining records.")
            g["notes"].append(
                f"Discovery: {len(g['queries'])} attempted searches. Catalogue leads and samples do not establish original observations.")
            if not g["rows"]:
                g["notes"].append("No compatible service identified in this search; data may still exist.")
    return groups
