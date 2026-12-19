"""Pinned companion catalogue and reviewed host-only operations.

A descriptor is passive metadata, never an executor, credential or permission.
New companion versions require an explicit source update and verification.
"""
import hashlib
from pathlib import Path
from .contracts import exact, read_record

PROTOCOL = "groundsurf.capabilities.v1"
# Public SHA-256 of the verified Thermal J2.3 catalogue, not a credential.
THERMAL_SHA256 = "3bcdf4d9e6a03879c51364091a856be573bb3e4e6775928d210a7c0350738b9e"  # pragma: allowlist secret
THERMAL_IDS = frozenset("thermal." + route + ".open.v1" for route in (
    "closed-loop", "site-evidence", "borefield", "deep-resource", "well-test",
    "reservoir-simulation", "thermal-response",
))
SITE_REPORT = "site-intelligence.report.review.v1"
BRANDENBURG = "connector.brandenburg.water-protection.v1"
EXPORT = "connector.thermal-location.export.v1"
HOST_IDS = frozenset((SITE_REPORT, BRANDENBURG, EXPORT))
KEYS = frozenset((
    "id", "purpose", "application", "state", "installed", "headless",
    "inputSchema", "outputSchema", "requiredEvidence", "units", "crs",
    "assumptions", "limitations", "softwareVersion", "methodReferences",
    "validation", "computationalRequirements", "licence", "approvalRequired",
    "execution", "cancellation",
))


def thermal_navigation(raw=None):
    if raw is None:
        raw = Path(__file__).with_name("thermal_navigation_catalogue.json").read_bytes()
    if not isinstance(raw, bytes) or len(raw) > 65536:
        raise ValueError("Invalid companion catalogue size.")
    doc = read_record(raw, limit=65536)
    exact(doc, ("protocol", "capabilities"))
    if doc["protocol"] != PROTOCOL or not isinstance(doc["capabilities"], list):
        raise ValueError("Unsupported companion capability protocol.")
    entries = doc["capabilities"]
    if len(entries) != len(THERMAL_IDS):
        raise ValueError("Incomplete or duplicate companion catalogue.")
    ids = set()
    for entry in entries:
        exact(entry, KEYS)
        if (entry["id"] not in THERMAL_IDS or entry["id"] in ids
                or entry["application"] != "GroundSurf Thermal"
                or entry["state"] != "experimental" or entry["installed"] is not None
                or entry["headless"] is not False or entry["approvalRequired"] is not True
                or entry["softwareVersion"] != "0.7.2-j23-preview"):
            raise ValueError("Unrecognised or promoted companion capability.")
        ids.add(entry["id"])
    if hashlib.sha256(raw).hexdigest() != THERMAL_SHA256:
        raise ValueError("Companion catalogue bytes changed; requalification required.")
    return entries


def host_navigation():
    def descriptor(ident, purpose, app, required, inputs, outputs, limitations, method):
        return dict(id=ident, purpose=purpose, application=app, state="experimental",
                    installed=None, headless=False, inputSchema=inputs, outputSchema=outputs,
                    requiredEvidence=required, units="Declared source units; no implicit conversion",
                    crs="EPSG:4326 point; preserve native source CRS",
                    assumptions=["User-reviewed location association"], limitations=limitations,
                    softwareVersion="Connector 0.10.0 preview",
                    methodReferences=[method], validation="Existing native validators and explicit review",
                    computationalRequirements="Local host; bounded source query only when approved",
                    licence="Connector GPL-3.0-or-later; separate source terms apply",
                    approvalRequired=True, execution="Trusted host adapter; no headless execution",
                    cancellation="Host controls; no unreviewed result accepted")
    return [
        descriptor(SITE_REPORT, "Review original Site Intelligence report", "GroundSurf Site Intelligence",
                   ["Exact site", "Native evidence manifest"], "groundsurf.site-evidence/1.2.0",
                   "groundsurf.scientific-investigation.v1",
                   ["Manual native export/import; report status is not independent validation"],
                   "Existing scientific_exchange._site"),
        descriptor(BRANDENBURG, "Review official Brandenburg groundwater protection at a point", "QGIS Connector",
                   ["Reviewed German point within provider search extent"], "groundsurf.thermal.site.v1",
                   "groundsurf.thermal.location-evidence.v1",
                   ["Partial point coverage", "No drilling or regulatory clearance", "Outside pilot use manual official source review"],
                   "J2.1 WFS point/polygon intersection"),
        descriptor(EXPORT, "Export retained reviewed location evidence for Thermal", "QGIS Connector",
                   ["Current exact site evidence and original response dependency"],
                   "groundsurf.scientific-investigation.v1", "groundsurf.thermal.location-evidence.v1",
                   ["Manual Thermal import and review; no calculation or automatic launch"],
                   "J2.1 reviewed file exchange"),
    ]


def extend(entries):
    combined = list(entries) + thermal_navigation() + host_navigation()
    ids = [r["id"] for r in combined]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate scientific capability identifier.")
    return combined
