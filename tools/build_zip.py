"""Build a source-only QGIS install-from-ZIP package. No dependency downloads."""

import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
folder = root / "groundsurf_geothermal"
output = root / "GroundSurf-Studio-Connector-0.10.1.zip"
allowed_suffixes = {".py", ".html", ".json", ".txt"}
licences = {"LICENSE", "LICENSE-GPL-2.0-original"}
members = []
for path in sorted(folder.rglob("*")):
    relative = path.relative_to(folder)
    if "__pycache__" in relative.parts or "web_studio" in relative.parts:
        continue
    if path.is_symlink() or any(part.startswith(".") for part in relative.parts):
        raise ValueError(f"Unexpected linked or hidden package member: {relative}")
    if path.is_dir():
        continue
    if not path.is_file() or (path.suffix not in allowed_suffixes and path.name not in licences):
        raise ValueError(f"Unexpected package file type: {relative}")
    if path.stat().st_mode & 0o111:
        raise ValueError(f"Unexpected executable package member: {relative}")
    members.append((path, Path("groundsurf_geothermal") / relative))
with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as z:
    for path, member in members:
        info = zipfile.ZipInfo(member.as_posix(), (2026, 12, 19, 0, 0, 0))
        info.create_system = 3
        info.external_attr = 0o100644 << 16
        z.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
print(output)
