"""Reviewed location staging and exact retained exports, independent of the QGIS GUI."""
from ..core import scientific_manifest as manifest
from ..core.contracts import canonical, read_record
from ..core import orchestration
from . import brandenburg_thermal as provider
from .persistent import Investigation

def site_at(investigation, name, lon, lat):
    from ..core.orchestration import site_at as make_site
    site = make_site(investigation, provider.clean(name,150) or "Geothermal investigation point", lon, lat)
    provider.point(site)
    return site

def stage(data, evidence, raw, approved):
    if approved is not True or evidence.get("investigationId") != data.id:
        raise ValueError("Explicit review and matching investigation required.")
    records=evidence.get("records",[])
    if not records:
        raise ValueError("No reviewed query record.")
    regenerated=provider.evaluate(evidence["site"],data.id,raw,records[0]["observedOn"])
    if regenerated!=evidence:
        raise ValueError("Evidence differs from original WFS response.")
    staged=Investigation.decode(data.encode())
    site=evidence["site"]
    source=manifest.record(data.id,"QGIS Connector",data.id,site["id"]+":wfs","evidence",
                            "Brandenburg official WFS response","groundsurf.brandenburg.wfs-response.v1",raw,
                            metadata=dict(source=provider.SOURCE,query=provider.query_params(provider.point(site)),
                                          observedOn=records[0]["observedOn"],site=site))
    derived=manifest.record(data.id,"QGIS Connector",data.id,site["id"]+":thermal-location","evidence",
                             "Thermal groundwater protection point evidence",evidence["schema"],canonical(evidence),
                             dependencies=[dict(sha256=source["contentSha256"],role="Original official WFS response")],
                             metadata=dict(siteId=site["id"],coverage="partial",status="not-verified"))
    for entry in (source,derived):
        manifest.add(staged.science,entry)
    staged.encode()
    return staged,canonical(evidence)



def retain_site(data, site, approved, report_id=None):
    if approved is not True:
        raise ValueError("Explicit site review required.")
    site = orchestration.validate_site(data.id, site)
    staged = Investigation.decode(data.encode())
    dependencies = []
    if report_id is not None:
        candidates = [r for p, r in orchestration.report_sites(staged.science)
                      if p == site and r == report_id]
        if len(candidates) != 1:
            raise ValueError("Site report association changed; review again.")
        original = next(r for r in manifest.current(staged.science)
                        if r["objectId"] == report_id)
        dependencies = [dict(sha256=original["contentSha256"], role="Original site report")]
    entry = manifest.record(data.id, "QGIS Connector", data.id, "reviewed-thermal-point",
                            "evidence", "Reviewed geothermal investigation point",
                            "groundsurf.thermal.site.v1", canonical(site),
                            dependencies=dependencies,
                            metadata=dict(classification="User-reviewed point, not surveyed or regulatory clearance"))
    manifest.add(staged.science, entry)
    staged.encode()
    if selected_site(staged) != site:
        raise ValueError("Selected point is archived or changed; review its revision before reusing.")
    return staged


def selected_site(data):
    data.encode()
    rows = orchestration._records(data.science, "groundsurf.thermal.site.v1")
    if len(rows) != 1:
        return None
    r = rows[0]
    if (r["application"] != "QGIS Connector" or r["projectId"] != data.id
            or r["nativeId"] != "reviewed-thermal-point"):
        return None
    return orchestration.validate_site(data.id, read_record(manifest.payload(r)))


def retained_export(data, site):
    """No new network request. Recheck exact current original bytes before export."""
    data.encode()
    site = orchestration.validate_site(data.id, site)
    rows = [(r, o) for p, r, o in orchestration.retained_locations(data.science) if p == site]
    if len(rows) != 1:
        raise ValueError("No unique current original-response-linked location evidence.")
    entry, original = rows[0]
    raw = manifest.payload(entry)
    evidence = read_record(raw, limit=16*1024**2)
    if not evidence.get("records"):
        raise ValueError("No retained reviewed record.")
    regenerated = provider.evaluate(site, data.id, manifest.payload(original),
                                    evidence["records"][0]["observedOn"])
    if canonical(regenerated) != raw:
        raise ValueError("Retained evidence differs from original response.")
    return raw
