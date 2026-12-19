"""Bounded, opt-in official WFS point query. No negative regulatory inference.
Run with QGIS/system Python with GDAL/OGR and PROJ available.
"""
import datetime
import json
import hashlib
import math
import re
import uuid
from osgeo import ogr, osr

ENDPOINT = "https://maps.brandenburg.de/services/wfs/wsg"
METADATA = "https://geoportal.brandenburg.de/detailansichtdienst/render?url=https%3A%2F%2Fgeoportal.brandenburg.de%2Fgs-json%2Fxml%3Ffileid%3D4454b379-25e5-41bb-9075-a323b2f0ba3d&view=gdibb"
LIMIT = 8_000_000
COUNT = 100
SOURCE = {"publisher": "Landesamt für Umwelt Brandenburg", "dataset": "Wasserschutzgebiete im Land Brandenburg", "url": METADATA, "licence": "Datenlizenz Deutschland – Namensnennung 2.0", "version": None}
def identity(value):
    if not isinstance(value, str) or str(uuid.UUID(value)) != value:
        raise ValueError("Invalid identity")
    return value

def clean(value, size):
    return re.sub(r"[\x00-\x1f]", " ", str(value or "")).strip()[:size]

def point(site):
    if not isinstance(site, dict) or set(site) != {"schema","id","name","jurisdiction","crs","geometry"} or site["schema"] != "groundsurf.thermal.site.v1" or site["jurisdiction"] != "DE" or site["crs"] != "EPSG:4326":
        raise ValueError("Expected a German site in EPSG:4326")
    identity(site["id"])
    if not isinstance(site["name"], str) or not site["name"].strip() or len(site["name"]) > 200 or clean(site["name"], 200) != site["name"]:
        raise ValueError("Invalid site name")
    g = site["geometry"]
    if not isinstance(g, dict) or set(g) != {"type","coordinates"} or g["type"] != "Point":
        raise ValueError("Point only; polygon coverage is not supported")
    xy = g["coordinates"]
    if not isinstance(xy,list) or len(xy) != 2 or not all(type(v) in (float,int) and math.isfinite(v) for v in xy):
        raise ValueError("Invalid coordinates")
    lon, lat = xy
    # Search extent only, NOT a state boundary or a coverage assertion.
    if not 11.4 <= lon <= 14.8 or not 51.3 <= lat <= 53.5:
        raise ValueError("Outside Brandenburg search window")
    s,t = osr.SpatialReference(),osr.SpatialReference()
    for crs,epsg in ((s,4326),(t,25833)):
        crs.ImportFromEPSG(epsg)
        crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    x,y,_ = osr.CoordinateTransformation(s,t).TransformPoint(lon,lat)
    p = ogr.Geometry(ogr.wkbPoint)
    p.AddPoint_2D(x,y)
    return p

def query_params(p):
    x,y=p.GetX(),p.GetY()
    q={"service":"WFS","version":"2.0.0","request":"GetFeature","typeNames":"wasser_wsg:Wasserschutzgebiete","count":COUNT,"outputFormat":"GEOJSON","srsName":"EPSG:25833","bbox":f"{x-10:.3f},{y-10:.3f},{x+10:.3f},{y+10:.3f},EPSG:25833"}
    return q

def evaluate(site, investigation, raw, observed_on):
    p=point(site)
    identity(investigation)
    if not isinstance(raw,bytes) or len(raw)>LIMIT:
        raise ValueError("Response size")
    from .research_http import decode
    r=decode(raw)
    if not isinstance(r,dict) or r.get("type")!="FeatureCollection" or r.get("crs",{}).get("properties",{}).get("name")!="EPSG:25833" or not isinstance(r.get("features"),list) or len(r["features"])>COUNT:
        raise ValueError("Unexpected WFS response / CRS")
    records=[]
    ids=set()
    sha=hashlib.sha256(raw).hexdigest()
    for f in r["features"]:
        if f.get("type")!="Feature" or not isinstance(f.get("properties"),dict) or not isinstance(f.get("geometry"),dict) or f["geometry"].get("type") not in ("Polygon","MultiPolygon"):
            raise ValueError("Invalid feature")
        g=ogr.CreateGeometryFromJson(json.dumps(f["geometry"],allow_nan=False))
        if g is None or g.IsEmpty() or not g.IsValid():
            raise ValueError("Invalid polygon")
        if not g.Intersects(p):
            continue
        props=f["properties"]
        fid=clean(props.get("GmlID"),150)
        name=clean(props.get("KLARNAME"),100)
        zone=clean(props.get("SCHUTZZONE"),80)
        if not fid or not name or not zone or fid in ids:
            raise ValueError("Missing or duplicate feature identity")
        ids.add(fid)
        regulation=clean(props.get("FUNDSTELLE"),90)
        records.append(dict(id=fid,category="groundwater-protection",coverage="partial",observation="intersection",source=SOURCE.copy(),observedOn=observed_on,validThrough=None,method=f"EPSG:25833 point intersects official mapped polygon: {name}; {zone}; {fid}. Regulation reference: {regulation}. Point only; confirm legal boundary and restrictions. WFS SHA-256: {sha}."))
    if not records:
        records.append(dict(id="bb-wsg-query",category="groundwater-protection",coverage="partial",observation="unknown",source=SOURCE.copy(),observedOn=observed_on,validThrough=None,method=f"No intersecting polygon in bounded response. Coverage and legal status not established; not evidence of absence. WFS SHA-256: {sha}."))
    return dict(schema="groundsurf.thermal.location-evidence.v1",investigationId=investigation,site=site,region="Brandenburg (provider search scope)",municipality=None,records=records)

def acquire(site,investigation,cancel=lambda:False):
    from .research_http import fetch
    raw=fetch(ENDPOINT,query_params(point(site)),cancel=cancel,limit=LIMIT)
    return evaluate(site,investigation,raw,datetime.date.today().isoformat()),raw
