"""Provider-independent heat-pump investigation proposals and reviewed dispatch.

Uses the shared manifest; no QGIS, network, numerical engines or AI imports.
Only the host can supply adapters and grant one-use review authority.
The passive plan never serialises an approval, command, path or executable.
"""
import copy
import re
import uuid
from .contracts import canonical, digest, exact, number, read_record, text
from . import scientific_manifest as manifest
from .navigation_registry import SITE_REPORT, BRANDENBURG, EXPORT, HOST_IDS
from .registry import catalogue

GOAL = "ground-source-heat-pump"
LOCATION = "groundsurf.thermal.location-evidence.v1"
ORIGINAL = "groundsurf.brandenburg.wfs-response.v1"
REPORT = "groundsurf.site-evidence/1.2.0"


def goal(request):
    if not isinstance(request, str) or not request.strip() or len(request) > 4000:
        return None
    q = request.casefold()
    if re.search(r"\b(?:do not|don't|never|cancel|without|not|exclude)\b", q):
        return None
    if (re.search(r"\b(?:ground[- ]source heat pump|geothermal heat pump|erdwärmepumpe|pompa ciepła gruntowa|gruntowa pompa ciepła)\b", q)
            and re.search(r"\b(?:site|suitab\w*|explore|standort|eignung|działk\w*|lokalizac\w*|przydatno\w*)\b", q)
            and not re.search(r"\b(?:uncertainty|ensemble|borefield|compare|simulation|calculate)\b", q)):
        return GOAL
    return None


def site_at(investigation, name, lon, lat):
    ident = str(uuid.UUID(investigation))
    if ident != investigation:
        raise ValueError("Noncanonical investigation identity.")
    number(lon, -180, 180)
    number(lat, -90, 90)
    text(name, 150)
    coords = [round(float(lon), 7), round(float(lat), 7)]
    return dict(schema="groundsurf.thermal.site.v1",
                id=str(uuid.uuid5(uuid.UUID(ident), "thermal-point:" + str(coords))),
                name=name, jurisdiction="DE", crs="EPSG:4326",
                geometry=dict(type="Point", coordinates=coords))


def validate_site(investigation, site):
    exact(site, ("schema", "id", "name", "jurisdiction", "crs", "geometry"))
    exact(site["geometry"], ("type", "coordinates"))
    xy = site["geometry"]["coordinates"]
    if not isinstance(xy, list) or len(xy) != 2:
        raise ValueError("Expected one site point.")
    if site != site_at(investigation, site["name"], *xy):
        raise ValueError("Expected exact German EPSG:4326 investigation point.")
    return copy.deepcopy(site)


def _records(science, fmt):
    report = manifest.dependency_report(science)
    return [r for r in manifest.current(science)
            if r["format"] == fmt and r["kind"] == "evidence"
            and report[r["objectId"]]["state"] == "Current" and r["payload"] is not None]


def report_sites(science):
    """Native report coordinates, not authentication or automatic site approval."""
    science = manifest.validate(science)
    rows = []
    for r in _records(science, REPORT):
        try:
            document = read_record(manifest.payload(r), limit=16 * 1024**2)
            report = document["report"]
            if report["country"]["code"] != "DE":
                continue
            p = report["site"]
            site = site_at(science["investigationId"], p["label"][:150],
                           p["longitude"], p["latitude"])
            rows.append((site, r["objectId"]))
        except (KeyError, TypeError, ValueError, IndexError):
            continue
    return rows


def retained_locations(science):
    """Return only exact current envelope candidates with a linked original.

    Re-evaluate the original WFS bytes with the native provider before export.
    """
    science = manifest.validate(science)
    originals = _records(science, ORIGINAL)
    rows = []
    for r in _records(science, LOCATION):
        try:
            evidence = read_record(manifest.payload(r), limit=16 * 1024**2)
            if evidence["schema"] != LOCATION or evidence["investigationId"] != science["investigationId"]:
                continue
            site = validate_site(science["investigationId"], evidence["site"])
            if len(r["dependencies"]) != 1:
                continue
            deps = [o for o in originals if o["contentSha256"] == r["dependencies"][0]["sha256"]
                    and o["metadata"].get("site") == site]
            if len(deps) == 1:
                rows.append((site, r, deps[0]))
        except (KeyError, TypeError, ValueError, IndexError):
            continue
    return rows


def plan(request, science, site=None):
    if not isinstance(request, str) or not request.strip() or len(request) > 4000:
        raise ValueError("Enter an intention of 1–4,000 characters.")
    science = manifest.validate(science)
    ident = science["investigationId"]
    site = validate_site(ident, site) if site is not None else None
    recognised = goal(request)
    descriptions = {x["id"]: x for x in catalogue()["capabilities"]}
    links = manifest.dependency_report(science)
    known = []
    missing = []
    steps = []
    def add(capability, state, reason):
        d = descriptions[capability]
        steps.append(dict(capability=capability, state=state, purpose=d["purpose"],
                          reason=reason, approvalRequired=d["approvalRequired"]))
    if recognised != GOAL:
        missing.append("Select a supported investigation goal; no automatic action.")
    elif site is None:
        missing.append("Choose and review one exact site.")
    else:
        reports = [r for p, r in report_sites(science) if p["id"] == site["id"]]
        locations = [(p, r, o) for p, r, o in retained_locations(science) if p == site]
        known.append("Selected point: " + site["name"])
        if reports:
            known.append("Original Site Intelligence report retained; reported findings still require review.")
            add(SITE_REPORT, "retained", "Matching point coordinates; not independent certification.")
        else:
            missing.append("Matching Site Intelligence report or other reviewed environmental evidence.")
            add(SITE_REPORT, "review-required", "Import the native report through the reviewed file exchange.")
        x, y = site["geometry"]["coordinates"]
        in_scope = 11.4 <= x <= 14.8 and 51.3 <= y <= 53.5
        if len(locations) == 1:
            known.append("Retained point groundwater-protection envelope with current original response link.")
            add(BRANDENBURG, "retained", "Partial coverage; freshness and legal applicability remain unverified.")
            add(EXPORT, "review-required", "Reuse exact reviewed location evidence, without another query.")
        elif len(locations) > 1:
            missing.append("Ambiguous retained location evidence; review original scientific objects.")
            add(EXPORT, "blocked", "Multiple retained candidates; no automatic selection.")
        else:
            missing.append("Reviewed current official groundwater-protection evidence.")
            add(BRANDENBURG, "review-required" if in_scope else "unavailable",
                "Confirm point and provider scope before the bounded query." if in_scope
                else "Outside pilot search window; use official local sources manually.")
            add(EXPORT, "blocked", "No unique current original-response-linked location envelope.")
        missing.extend(["Other environmental constraints and site-specific permissions",
                        "Ground properties, reviewed geology, borehole geometry, heat demand and COP"])
        add("thermal.site-evidence.open.v1", "manual",
            "Open the saved file in Thermal; native review is required. No runtime detection or launch.")
        add("thermal.closed-loop.open.v1", "manual",
            "Use reviewed physical inputs in Thermal. Studio interpretation may be needed first; no suitability or design result yet.")
    result = dict(protocol="groundsurf.investigation-plan.v1", investigationId=ident,
                  goal=recognised, intention=request, site=site, known=known, missing=missing,
                  steps=steps, evidenceState={k: v["state"] for k, v in links.items()},
                  context=digest(dict(heads=science["heads"], archived=sorted(science["archived"]),
                                      site=site, registry=descriptions)))
    return result


def create_controller(adapters):
    """Return proposal/dispatch operations and a distinct trusted-host authority.

    Adapters are supplied by the host, never from a proposal or imported JSON.
    Native approval/review is still required inside an adapter. This is not a
    security sandbox against malicious local Python code.
    """
    if set(adapters) - HOST_IDS or any(not callable(v) for v in adapters.values()):
        raise ValueError("Unregistered orchestration adapter.")
    trusted = dict(adapters)
    pending = {}

    def candidate(value, capability):
        if capability not in trusted or not any(s["capability"] == capability and
                s["state"] == "review-required" for s in value["steps"]):
            raise ValueError("Capability is unavailable, passive, blocked or already retained.")

    class Operations:
        def propose(self, request, science, site=None):
            return plan(request, science, site)

        def prepare(self, request, science, site, capability):
            value = plan(request, science, site)
            candidate(value, capability)
            if len(pending) >= 16:
                raise ValueError("Close a pending review first.")
            token = str(uuid.uuid4())
            pending[token] = (digest(value), capability, False)
            return dict(reviewId=token, digest=digest(value), capability=capability)

        def dispatch(self, review_id, reviewed_digest, request, science, site):
            entry = pending.pop(review_id, None)
            if not entry or entry != (reviewed_digest, entry[1], True):
                raise ValueError("Exact reviewed host selection required.")
            current_plan = plan(request, science, site)
            if digest(current_plan) != reviewed_digest:
                raise ValueError("Investigation changed; review the new plan.")
            candidate(current_plan, entry[1])
            return trusted[entry[1]](copy.deepcopy(current_plan["site"]))

    class Authority:
        def approve(self, review_id, reviewed_digest):
            entry = pending.get(review_id)
            if not entry or entry[0] != reviewed_digest:
                raise ValueError("Unknown or changed review.")
            pending[review_id] = (entry[0], entry[1], True)

        def decline(self, review_id):
            pending.pop(review_id, None)

    return Operations(), Authority()
