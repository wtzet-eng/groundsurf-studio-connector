"""Local, bounded evidence exchange with the separately distributed Studio application."""

import base64
import hashlib
import json
import os
import platform
import re
from pathlib import Path
import tempfile

RECEIVER = "GroundSurf-Studio-Connector-Receiver.html"
# Public SHA-256 integrity pin of the separately distributed browser receiver; not a credential.
DIGEST = (
    "7ab8795674fb034d74f6bf6b210b6ca16251155c505eadd41b6dc7deebce865e"  # pragma: allowlist secret
)
MARK = b'<meta name="groundsurf-connector" content="5"'
TERRAIN = (
    "manifest.json",
    "terrain/dem.tif",
    "imagery/orthophoto.tif",
    "metadata/preview.json",
    "metadata/provenance.json",
    "metadata/validation.json",
)
LIMIT = 64 * 1024**2


def desktop_installations():
    system = platform.system()
    if system == "Windows":
        for root in ("LOCALAPPDATA", "ProgramFiles"):
            if os.environ.get(root):
                for sub in ("GroundSurf Studio", "Programs/GroundSurf Studio"):
                    app = Path(os.environ[root]) / sub
                    yield app / "GroundSurf Studio.exe", app / "resources/app"
    elif system == "Darwin":
        for root in (Path("/Applications"), Path.home() / "Applications"):
            app = root / "GroundSurf Studio.app/Contents"
            yield app / "MacOS/GroundSurf Studio", app / "Resources/app"
    else:
        for prefix in (Path("/usr"), Path("/usr/local")):
            yield prefix / "bin/groundsurf-studio", prefix / "lib/groundsurf-studio/app"


INVESTIGATION_MARK = b'<meta name="groundsurf-scene" content="1"'


INVESTIGATION_SCHEMA_MARK = b'<meta name="groundsurf-investigation" content="2"'
PORTABLE_VERSION = re.compile(rb'<meta name="groundsurf-portable" content="([^"]{1,80})"')
VERSION = re.compile(r"(\d{1,5})\.(\d{1,5})\.(\d{1,5})(?:-preview\.(\d{1,5})(?:\.(\d{1,5}))?)?")


def version_key(value):
    match = VERSION.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ValueError("Unsupported Studio version.")
    a, b, c, preview, patch = match.groups()
    return int(a), int(b), int(c), preview is None, int(preview or 0), int(patch or 0)


def read_receiver(path):
    """Inspect local portable HTML without executing it; caller establishes trust."""
    path = Path(path)
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("Choose a local Studio offline HTML file.")
    with path.open("rb") as stream:
        data = stream.read(32 * 1024**2 + 1)
    if not 0 < len(data) <= 32 * 1024**2:
        raise ValueError("Studio receiver exceeds the size limit.")
    header = data[:10000].split(b"</head>", 1)[0]
    version = PORTABLE_VERSION.search(header)
    if not version or INVESTIGATION_MARK not in header or INVESTIGATION_SCHEMA_MARK not in header:
        raise ValueError("Studio receiver does not support persistent investigations (protocol 2).")
    version = version.group(1).decode("ascii")
    version_key(version)
    return data, {"application": "groundsurf-studio", "version": version,
                  "transfer_protocols": [2], "evidence_schema": "persistent-investigation/2",
                  "sha256": hashlib.sha256(data).hexdigest()}


def approved_receiver(path, digest):
    """Never use an unapproved or subsequently changed local HTML application."""
    if not path or not digest:
        return None
    try:
        data, info = read_receiver(path)
        if info["sha256"] == digest:
            return data, info
    except (OSError, ValueError):
        pass
    return None


def compatible_desktop(exe, app, investigation=False):
    try:
        return (
            exe.is_absolute()
            and app.is_absolute()
            and exe.is_file()
            and os.access(exe, os.X_OK)
            and any(
                mark in (app / "dist/index.html").read_bytes()[:10000]
                for mark in ((INVESTIGATION_MARK,) if investigation else (MARK, MIXED_MARK))
            )
            and (not investigation or INVESTIGATION_SCHEMA_MARK in
                 (app / "dist/index.html").read_bytes()[:10000])
            and b"'--groundsurf-transfer'" in (app / "desktop/main.cjs").read_bytes()
        )
    except OSError:
        return False


def desktop(investigation=False):
    candidates = []
    for exe, app in desktop_installations():
        if compatible_desktop(exe, app, investigation):
            try:
                meta = json.loads((app / "package.json").read_text(encoding="utf-8"))
                if meta.get("name") != "groundsurf-studio":
                    continue
                rank = version_key(meta.get("version"))
            except (OSError, ValueError, TypeError):
                if investigation:
                    continue
                rank = (0, 0, 0, False, 0, 0)
            candidates.append((rank, exe))
    if candidates:
        return max(candidates, key=lambda entry: entry[0])[1]


def desktop_launch_arguments(exe, path, parent, investigation=False):
    """Recheck the known installation and private transfer immediately before launch."""
    exe = Path(exe)
    if not any(
        exe == candidate and compatible_desktop(candidate, app, investigation)
        for candidate, app in desktop_installations()
    ):
        raise ValueError("Desktop Studio is not a compatible known installation.")
    root = Path(parent).resolve(strict=True)
    path = Path(path)
    if not path.is_absolute() or path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Invalid desktop transfer path.")
    resolved = path.resolve(strict=True)
    if (
        resolved.parent.parent != root
        or resolved.name != "evidence.gstransfer"
        or not resolved.is_file()
        or not 0 < resolved.stat().st_size <= 96 * 1024**2
    ):
        raise ValueError("Invalid desktop transfer file.")
    return str(exe), ["--groundsurf-transfer", str(resolved)]


def portable(paths):
    for path in paths:
        try:
            path = Path(path)
            if path.is_file() and path.stat().st_size <= 32 * 1024**2:
                data = path.read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                if (digest == DIGEST and MARK in data) or (
                    digest in (MIXED_DIGEST, RESEARCH_DIGEST, INVESTIGATION_DIGEST)
                    and MIXED_MARK in data
                ):
                    return data
        except OSError:
            continue


MIXED_MARK = b'<meta name="groundsurf-connector" content="6"'
MIXED_DIGEST = (
    "777844f5d840b954e1a08d98f90307b9a597589a7cfeb879baf6f44db451d5f5"  # pragma: allowlist secret
)


RESEARCH_DIGEST = (
    "d357835d000dbb8cb047c6cef1bd78656081baf995e5454f2bb41050243ece7a"  # pragma: allowlist secret
)


def mixed_portable(paths):
    for path in paths:
        try:
            path = Path(path)
            if path.is_file() and path.stat().st_size <= 32 * 1024**2:
                data = path.read_bytes()
                if (
                    hashlib.sha256(data).hexdigest()
                    in (MIXED_DIGEST, RESEARCH_DIGEST, INVESTIGATION_DIGEST)
                    and MIXED_MARK in data
                ):
                    return data
        except OSError:
            continue


def prepare(folder, boreholes, intervals=False):
    from .package import validate

    root = Path(folder).resolve(strict=True)
    names = (
        ("borehole-intervals.csv",)
        if intervals
        else (("boreholes.geojson",) if boreholes else TERRAIN)
    )
    if names == TERRAIN and (root / "investigation.json").exists():
        names += ("investigation.json", "boreholes.geojson")
        spec = root / "investigation.json"
        if spec.is_symlink() or spec.stat().st_size > 256000:
            raise ValueError("Invalid investigation manifest.")
        if json.loads(spec.read_bytes()).get("geological_map"):
            names += ("geological-map.png",)
    research = names == TERRAIN and (root / "research.json").is_file()
    if research:
        spec = root / "research.json"
        if spec.is_symlink() or spec.stat().st_size > 32000:
            raise ValueError("Invalid research manifest.")
        item = json.loads(spec.read_bytes()).get("member")
        if item not in ("research.png", "research.geojson"):
            raise ValueError("Unexpected research member.")
        names = ("research.json", item)
    members = []
    total = 0
    for name in names:
        p = root / name
        if p.resolve(strict=True) != p or not p.is_file():
            raise ValueError("Transfer contains a linked or missing member.")
        size = p.stat().st_size
        total += size
        if (
            total > LIMIT
            or (name == "investigation.json" and size > 256000)
            or (research and size > 2 * 1024**2)
            or ((boreholes or name == "boreholes.geojson") and size > 8 * 1024**2)
            or (intervals and size > 2 * 1024**2)
        ):
            raise ValueError(
                "Transfer exceeds the automatic import limit. Use conventional import."
            )
        with p.open("rb") as f:
            data = f.read(size + 1)
        if len(data) != size:
            raise ValueError("Evidence changed while preparing transfer.")
        if intervals:
            from .bro_profiles import HEADER
            import csv
            import io

            rows = csv.reader(io.StringIO(data.decode("utf-8")))
            if next(rows, []) != HEADER.split(","):
                raise ValueError("Unexpected interval CSV header.")
            if not any(rows):
                raise ValueError("No geological intervals to transfer.")
        elif boreholes:
            obj = json.loads(data)
            if (
                obj.get("type") != "FeatureCollection"
                or not isinstance(obj.get("features"), list)
                or not 1 <= len(obj["features"]) <= 2000
            ):
                raise ValueError("Invalid borehole evidence collection.")
        members.append(dict(path=name, bytes=base64.b64encode(data).decode("ascii")))
    if research:
        from .resource_registry import validate as validate_resource

        header = json.loads(base64.b64decode(members[0]["bytes"]))
        validate_resource(header["resource"])
        if (
            header.get("schema") != "groundsurf-research/1"
            or header.get("crs") != "OGC:CRS84"
            or header.get("sha256")
            != hashlib.sha256(base64.b64decode(members[1]["bytes"])).hexdigest()
        ):
            raise ValueError("Invalid scientific evidence checksum or schema.")
    elif not boreholes and not intervals:
        validate(root)
    return json.dumps(dict(version=1, members=members), separators=(",", ":")).encode("ascii")


def launch_file(parent, payload, html=None):
    folder = Path(tempfile.mkdtemp(dir=parent))
    p = folder / ("Studio.html" if html else "evidence.gstransfer")
    with p.open("xb") as f:
        if html:
            if html.count(b"</head>") != 1:
                raise ValueError("Unsupported browser application.")
            head, tail = html.split(b"</head>", 1)
            f.write(head)
            f.write(b'<script type="application/json" id="groundsurf-local-transfer">')
            f.write(
                payload.replace(b"<", b"\\u003c")
                .replace(b">", b"\\u003e")
                .replace(b"&", b"\\u0026")
            )
            f.write(b"</script></head>")
            f.write(tail)
        else:
            f.write(payload)
    return p


def installer_link(page, system, machine):
    """Resolve only installers explicitly linked by the official Studio landing page."""
    from html.parser import HTMLParser
    from urllib.parse import urljoin, urlsplit

    landing = "https://studio.groundsurf.net/"
    x64 = machine.lower() in ("amd64", "x86_64", "x64")

    class Links(HTMLParser):
        def __init__(self):
            super().__init__()
            self.urls = []

        def handle_starttag(self, tag, attrs):
            href = dict(attrs).get("href")
            if tag == "a" and href:
                self.urls.append(urljoin(landing, href))

    parser = Links()
    parser.feed(page)
    for url in parser.urls:
        u = urlsplit(url)
        if u.scheme != "https" or u.query or u.username or u.password:
            continue
        if not (
            u.netloc == "studio.groundsurf.net"
            or (
                u.netloc == "github.com"
                and u.path.startswith("/wtzet-eng/groundsurf-studio-web/releases/download/")
            )
        ):
            continue
        name = u.path.split("/")[-1].lower()
        if system == "Windows" and x64 and "x64" in name and name.endswith(".exe"):
            return url
        if (
            system == "Darwin"
            and name.endswith(".dmg")
            and ("universal" in name or machine.lower() in name)
        ):
            return url
        if system == "Linux" and x64:
            if Path("/etc/debian_version").exists() and name.endswith("_amd64.deb"):
                return url
            if name.endswith("x86_64.appimage"):
                return url
    return None


INVESTIGATION_DIGEST = (
    "3636fcb4b8a2c00ed4b7e72ecd742d3111e9ed9bb9c852446a5959272d777142"  # pragma: allowlist secret
)


def investigation_receiver(legacy=False):
    from qgis.PyQt.QtCore import QStandardPaths
    from qgis.core import QgsSettings

    settings = QgsSettings()
    approved = approved_receiver(
        settings.value("GroundSurfConnect/investigationStudio", "", type=str),
        settings.value("GroundSurfConnect/investigationStudioHash", "", type=str),
    )
    if approved:
        return approved[0]
    if not legacy:
        return None
    downloads = Path(
        QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    )
    data = portable([downloads / "GroundSurf-Connector-0.9.1-Preview-5" / RECEIVER])
    return data if data and hashlib.sha256(data).hexdigest() == INVESTIGATION_DIGEST else None
