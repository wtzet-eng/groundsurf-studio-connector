"""Portable version 2 investigations containing immutable version 1 evidence packages."""

import base64
import csv
import hashlib
import io
import json
import math
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .handoff import TERRAIN, prepare
from .mixed_investigation import validate_payload
from ..core import scientific_manifest
from ..core.contracts import read_record

LIMIT = 64 * 1024**2
MAX_ITEMS = 32
LIMITATION = (
    "Review horizontal CRS, vertical datum, units, date and coverage before combining evidence."
)


def bounded(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError("Missing, linked or oversized file.")
    with path.open("rb") as handle:
        data = handle.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("Investigation size limit exceeded.")
    return data


def compact(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def title(value):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 160
        or any(ord(c) < 32 for c in value)
    ):
        raise ValueError("Enter a name of 1 to 160 printable characters.")
    return value.strip()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def wrap(name, data):
    return compact(
        dict(version=1, members=[dict(path=name, bytes=base64.b64encode(data).decode("ascii"))])
    ).encode()


def migrate(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Choose an original local file or directory.")
    if path.is_dir():
        if (path / "Investigation.gstransfer").is_file():
            return bounded(path / "Investigation.gstransfer")
        if (path / "landscape/manifest.json").is_file():
            path = path / "landscape"
        landscape = (path / "manifest.json").is_file()
        return prepare(
            path,
            not landscape and (path / "boreholes.geojson").is_file(),
            not landscape
            and not (path / "boreholes.geojson").is_file()
            and (path / "borehole-intervals.csv").is_file(),
        )
    data = bounded(path)
    if path.suffix.lower() == ".geojson":
        return wrap("boreholes.geojson", data)
    if path.suffix.lower() == ".csv":
        return wrap("borehole-intervals.csv", data)
    if path.suffix.lower() == ".pdf" and data.startswith(b"%PDF-") and len(data) <= 8 * 1024**2:
        return wrap("document.pdf", data)
    return data


def migration_packages(path):
    """Preserve separate interval tables alongside older borehole transfer folders."""
    path = Path(path)
    primary = migrate(path)
    packages = [(primary, path.stem[:150])]
    if (
        path.is_dir()
        and not (path / "Investigation.gstransfer").is_file()
        and not (path / "manifest.json").is_file()
        and not (path / "landscape/manifest.json").is_file()
        and (path / "boreholes.geojson").is_file()
        and (path / "borehole-intervals.csv").is_file()
    ):
        packages.append((prepare(path, True, True), "Original geological intervals"))
    return packages


def inspect(raw):
    obj = json.loads(raw)
    if (
        not isinstance(obj, dict)
        or set(obj) != {"version", "members"}
        or type(obj["version"]) is not int
        or obj["version"] != 1
    ):
        raise ValueError("Unsupported evidence envelope.")
    members = obj["members"]
    if not isinstance(members, list) or not 1 <= len(members) <= 10:
        raise ValueError("Invalid evidence inventory.")
    files = {}
    for member in members:
        if not isinstance(member, dict) or set(member) != {"path", "bytes"}:
            raise ValueError("Unexpected evidence member.")
        name = member["path"]
        if not isinstance(name, str) or name in files or not isinstance(member["bytes"], str):
            raise ValueError("Invalid or duplicate evidence member.")
        files[name] = base64.b64decode(member["bytes"], validate=True)
    names = set(files)
    area = {"crs": None, "bounds": None, "vertical": None, "units": None}
    if "mixed.json" in names:
        validate_payload(raw)
        mixed = json.loads(files["mixed.json"])
        area.update(crs=mixed.get("horizontal_crs"), bounds=mixed.get("native_bounds"))
        statuses = mixed["statuses"]
        summary = "Mixed evidence · " + ", ".join(
            k for k, v in statuses.items() if v["state"] in ("acquired", "partially acquired")
        )
    elif names in (
        set(TERRAIN),
        set(TERRAIN) | {"boreholes.geojson", "investigation.json"},
        set(TERRAIN) | {"boreholes.geojson", "investigation.json", "geological-map.png"},
    ):
        from .package import validate

        with tempfile.TemporaryDirectory() as tmp:
            for name in TERRAIN:
                member_path = Path(tmp) / name
                member_path.parent.mkdir(parents=True, exist_ok=True)
                member_path.write_bytes(files[name])
            manifest = validate(tmp)
        area.update(
            crs=manifest["grid"]["crsWkt"],
            bounds=manifest["frame"]["extent"],
            vertical=manifest["verticalDatum"],
            units=manifest["elevationUnits"],
        )
        summary = "Landscape · " + manifest["terrainRole"] + " and aerial imagery"
        if "investigation.json" in files:
            combined = json.loads(files["investigation.json"])
            for name, key in (
                ("manifest.json", "terrain_manifest_sha256"),
                ("boreholes.geojson", "boreholes_sha256"),
            ):
                if hashlib.sha256(files[name]).hexdigest() != combined.get(key):
                    raise ValueError("Combined investigation evidence mismatch.")
            if "geological-map.png" in files and hashlib.sha256(
                files["geological-map.png"]
            ).hexdigest() != combined.get("geological_map", {}).get("sha256"):
                raise ValueError("Geological map checksum mismatch.")
            summary += " · borehole evidence"
    elif names in ({"research.geojson", "research.json"}, {"research.png", "research.json"}):
        meta = json.loads(files["research.json"])
        from .resource_registry import validate as validate_definition

        validate_definition(meta["resource"])
        area.update(
            crs=meta.get("crs"),
            bounds=meta.get("bounds"),
            vertical=meta.get("vertical_reference"),
            units=meta.get("units"),
        )
        data = files.get(meta.get("member"))
        if (
            meta.get("schema") != "groundsurf-research/1"
            or data is None
            or hashlib.sha256(data).hexdigest() != meta.get("sha256")
        ):
            raise ValueError("Research evidence integrity check failed.")
        summary = (
            "Scientific evidence · "
            + str(meta.get("resource", {}).get("title", "Published sample"))[:110]
        )
    elif names == {"boreholes.geojson"}:
        data = json.loads(files["boreholes.geojson"])
        rows = data.get("features")
        if (
            data.get("type") != "FeatureCollection"
            or not isinstance(rows, list)
            or not 0 < len(rows) <= 2000
            or any(
                not isinstance(r, dict) or (r.get("geometry") or {}).get("type") != "Point"
                for r in rows
            )
        ):
            raise ValueError("Expected a bounded borehole point collection.")
        for row in rows:
            xy = row["geometry"].get("coordinates")
            if (
                not isinstance(xy, list)
                or len(xy) < 2
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in xy[:2])
            ):
                raise ValueError("Invalid point coordinates.")
        header = data.get("groundsurf", {})
        area.update(
            crs="OGC:CRS84" if header.get("query_bounds_wgs84") else None,
            bounds=header.get("query_bounds_wgs84"),
        )
        summary = f"Boreholes · {len(rows)} locations"
    elif names == {"borehole-intervals.csv"}:
        from .bro_profiles import HEADER

        reader = csv.reader(io.StringIO(files["borehole-intervals.csv"].decode("utf-8-sig")))
        if next(reader, None) != HEADER.split(",") or not next(reader, None):
            raise ValueError("Unsupported interval columns or empty record inventory.")
        summary = "Boreholes · original interval table"
    elif "document.json" in names:
        from .document_evidence import NAMES, validate as validate_document

        original = names - {"document.json"}
        if len(original) != 1 or not original <= NAMES:
            raise ValueError("Unexpected document inventory.")
        name = next(iter(original))
        if len(files["document.json"]) > 2 * 1024**2:
            raise ValueError("Oversized document metadata.")
        doc = validate_document(json.loads(files["document.json"]), name, files[name])
        summary = "Documents · " + (doc["borehole"] or "Unassociated original")[:80]
        summary += f" · {len(doc['candidates'])} candidates · {len(doc['reviewed'])} reviewed"
    elif (
        names == {"document.pdf"}
        and len(files["document.pdf"]) <= 8 * 1024**2
        and files["document.pdf"].startswith(b"%PDF-")
    ):
        summary = "Documents · original PDF (uninterpreted)"
    else:
        raise ValueError("Unsupported evidence inventory.")
    canonical = compact(
        dict(
            version=1,
            members=[
                dict(path=k, bytes=base64.b64encode(files[k]).decode("ascii"))
                for k in sorted(files)
            ],
        )
    )
    return canonical, hashlib.sha256(canonical.encode()).hexdigest(), summary, area


class Investigation:
    def __init__(self):
        self.id = str(uuid.uuid4())
        self.name = "Unnamed investigation"
        self.items = []
        self.study_area = None
        self.history = []
        self.dirty = False
        self.science = scientific_manifest.empty(self.id)
        self.guided = None
        self.intention = None

    def add(self, raw, label=None, area=None):
        if len(raw) > LIMIT:
            raise ValueError("Evidence package exceeds the local limit.")
        content, digest, summary, original_area = inspect(raw)
        if any(item["sha256"] == digest for item in self.items):
            return False
        entry = dict(
            sha256=digest,
            name=title(label or summary),
            summary=summary,
            selected=True,
            acquired=now(),
            area=original_area,
            transfer=content,
        )
        if (
            len(self.items) >= MAX_ITEMS
            or sum(len(r["transfer"]) for r in self.items) + len(content) > LIMIT
        ):
            raise ValueError("Investigation size or item limit reached.")
        previous_history = self.history.copy()
        previous_dirty = self.dirty
        previous_science = self.science
        self.items.append(entry)
        self.event("added", digest)
        try:
            self.encode()
        except Exception:
            self.items.pop()
            self.history = previous_history
            self.dirty = previous_dirty
            self.science = previous_science
            raise
        return True

    def event(self, action, digest):
        self.history.append(dict(action=action, sha256=digest, time=now()))
        self.history = self.history[-1024:]
        self.dirty = True

    def details(self, item):
        members = {m["path"]: m["bytes"] for m in json.loads(item["transfer"])["members"]}

        def metadata(name):
            return json.loads(base64.b64decode(members[name], validate=True))

        lines = [item["summary"]]
        if "mixed.json" in members:
            for role, status in metadata("mixed.json")["statuses"].items():
                lines.append(f"{role}: {status['state']} — {status['note']}")
        if "boreholes.geojson" in members:
            points = metadata("boreholes.geojson")
            profiles = sum(
                bool(f.get("properties", {}).get("intervals")) for f in points["features"]
            )
            lines.append(
                f"{len(points['features'])} point records; {profiles} with embedded intervals."
            )
            header = points.get("groundsurf", {})
            for key in ("source", "attribution"):
                if header.get(key):
                    lines.append(str(header[key])[:500])
        if "research.json" in members:
            meta = metadata("research.json")
            for key in ("publisher", "licence", "attribution"):
                if meta["resource"].get(key):
                    lines.append(str(meta["resource"][key])[:500])
            if "research.geojson" in members:
                lines.append(
                    f"{len(metadata('research.geojson').get('features', []))} original feature records."
                )
        if "document.json" in members:
            doc = metadata("document.json")
            lines.append("Document association: " + doc["association"])
            lines.extend(doc["limitations"])
            if doc["source"].get("source_url"):
                lines.append(doc["source"]["source_url"])
        if "investigation.json" in members:
            lines.extend(
                str(note)[:500]
                for note in metadata("investigation.json").get("limitations", [])[:8]
            )
        return lines

    def limitations(self):
        areas = [r["area"] for r in self.items if r["selected"]]
        notes = [LIMITATION]
        for field, label in (
            ("crs", "Horizontal references"),
            ("vertical", "Vertical references"),
            ("units", "Elevation units"),
        ):
            values = {compact(a.get(field)) for a in areas if a and a.get(field)}
            if len(values) > 1:
                notes.append(label + " differ; keep observations separate until reviewed.")
            if any(
                not a or not a.get(field) or str(a.get(field)).lower() == "unknown" for a in areas
            ):
                notes.append(label + " missing or unknown for some evidence.")
        return notes

    def encode(self, selected=False):
        from .scientific_exchange import sync_evidence
        from .guided_model import validate as validate_guide
        if self.guided is not None:
            self.guided = validate_guide(self.guided)
        sync_evidence(self)
        self.check_specialists()
        from .intention_progress import validate as validate_intention
        validate_intention(self.intention, self.id)
        items = [r for r in self.items if r["selected"] or not selected]
        raw = compact(
            dict(
                version=2,
                study_area=self.study_area,
                id=self.id,
                name=title(self.name),
                items=items,
                history=self.history,
                limitations=self.limitations(),
                **({"science": self.science} if not selected else {}),
                **({"guided": self.guided} if not selected and self.guided is not None else {}),
                **({"intention": self.intention} if not selected and self.intention is not None else {}),
            )
        ).encode()
        if len(raw) > LIMIT:
            raise ValueError("Portable investigation exceeds 64 MiB.")
        return raw

    @classmethod
    def decode(cls, raw):
        if len(raw) > LIMIT:
            raise ValueError("Investigation exceeds 64 MiB.")
        d = read_record(raw, limit=LIMIT)
        if (
            not isinstance(d, dict)
            or d.get("version") != 2
            or not isinstance(d.get("items"), list)
            or len(d["items"]) > MAX_ITEMS
        ):
            raise ValueError("Unsupported investigation archive.")
        obj = cls()
        obj.id = str(uuid.UUID(d["id"]))
        obj.name = title(d["name"])
        obj.science = (scientific_manifest.validate(d["science"], obj.id) if "science" in d
                       else scientific_manifest.empty(obj.id))
        from .guided_model import validate as validate_guide
        obj.guided = validate_guide(d["guided"]) if "guided" in d else None
        from .intention_progress import validate as validate_intention
        obj.intention = validate_intention(d.get("intention"), obj.id)
        area = d.get("study_area")
        if area is not None and (
            not isinstance(area, dict)
            or set(area) != {"wkt", "crs"}
            or any(
                not isinstance(area[k], str) or not 0 < len(area[k]) <= 65536
                for k in ("wkt", "crs")
            )
        ):
            raise ValueError("Invalid investigation area.")
        obj.study_area = area
        history = d.get("history", [])
        if (
            not isinstance(history, list)
            or len(history) > 1024
            or any(
                not isinstance(ev, dict)
                or ev.get("action") not in ("added", "removed", "renamed", "selection")
                or not isinstance(ev.get("sha256"), str)
                or len(ev["sha256"]) != 64
                or not isinstance(ev.get("time"), str)
                for ev in history
            )
        ):
            raise ValueError("Unsupported investigation history.")
        obj.history = history
        for r in d["items"]:
            if not isinstance(r, dict) or set(r) != {
                "sha256",
                "name",
                "summary",
                "selected",
                "acquired",
                "area",
                "transfer",
            }:
                raise ValueError("Unexpected evidence metadata.")
            content, h, summary, area = inspect(r["transfer"])
            if (
                h != r["sha256"]
                or type(r["selected"]) is not bool
                or any(i["sha256"] == h for i in obj.items)
            ):
                raise ValueError("Evidence identity or checksum mismatch.")
            datetime.fromisoformat(r["acquired"])
            obj.items.append(
                dict(r, name=title(r["name"]), summary=summary, area=area, transfer=content)
            )
        obj.check_specialists()
        return obj

    def check_specialists(self):
        if any(r["format"] in ("groundsurf.qgis.evidence-table.v1","groundsurf.exchange.v2", "groundsurf.specialist.review.v1",
                               "groundsurf.terminal.job.v1", "groundsurf.qgis.review-scope.v1")
               for r in self.science["records"]):
            from .workspace import validate
            validate(self)

    def save(self, path):
        path = Path(path)
        data = self.encode()
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".gs-save-", delete=False) as out:
            tmp = Path(out.name)
        try:
            with tmp.open("wb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
