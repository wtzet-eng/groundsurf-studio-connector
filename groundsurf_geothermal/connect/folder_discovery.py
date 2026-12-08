"""Read-only shortlist from a folder chosen for this discovery run."""
import csv
import os
from pathlib import Path
import stat

FAMILIES = {
    "Delimited table": "csv tsv",
    "Workbook": "xlsx xls ods",
    "Report or document": "pdf docx odt",
    "Geotechnical exchange": "ags diggs",
    "Well log": "dlis lis",
    "LAS well log or LiDAR point cloud": "las",
    "GIS dataset": "gpkg shp geojson gml kml",
    "Raster or terrain": "tif tiff asc grd dem",
    "Geophysical data": "sgy segy sgy1 gpr dzt dt1 rd3 rad",
    "Model or mesh": "epc vtk vtu vtp vti vts vtr vtm",
    "GroundSurf exchange": "gstransfer gsresult gsthermal gsseasonal",
    "XML resource": "xml",
}
DIRECT = {"tif", "tiff", "gpkg", "shp", "geojson", "gstransfer", "gsresult", "gsthermal", "gsseasonal"}
REVIEW = {"csv", "tsv", "pdf", "xlsx", "xls", "ods", "docx", "odt"}
EXTENSIONS = {ext: family for family, extensions in FAMILIES.items()
              for ext in extensions.split()}


def table_hint(stream):
    first = stream.readline(4097)
    if len(first) > 4096:
        return "Header exceeds preview limit"
    try:
        line = first.decode("utf-8-sig")
        delimiter = csv.Sniffer().sniff(line, delimiters=",;\t").delimiter
        fields = {v.strip().casefold() for v in next(csv.reader([line], delimiter=delimiter))}
    except (UnicodeError, csv.Error, StopIteration):
        return "Header unrecognised"
    from .table_schema import propose
    roles = set(propose(fields).values())
    if {"hole", "top", "base"} <= roles:
        return "Possible borehole intervals (identifier and depth headers)"
    if fields & {"borehole_id", "hole_id", "bhid", "loca_id", "well_id"}:
        if fields & {"from", "from_m", "depth_from", "geol_top"} and fields & {
                "to", "to_m", "depth_to", "geol_base"}:
            return "Possible borehole intervals (identifier and depth headers)"
        if fields & {"x", "easting", "longitude"} and fields & {"y", "northing", "latitude"}:
            return "Possible borehole locations (identifier and coordinate headers)"
    if fields & {"sample_id", "samp_ref"} and fields & {"result", "value", "water_content"}:
        return "Possible laboratory measurements (sample and result headers)"
    return "Table header inspected; scientific role unknown"


def scan(folder, cancel=lambda: False, limit=5000, max_files=250):
    root = Path(folder)
    if not root.is_absolute() or not root.is_dir() or root.resolve() != root:
        raise ValueError("Choose a local directory directly, without links.")
    # On POSIX, pin every directory and open children relative to its descriptor.
    # A renamed link cannot redirect either the traversal or a header read.
    anchored = os.open in os.supports_dir_fd and os.scandir in os.supports_fd
    directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    files = []
    visited = skipped = errors = 0
    limited = False
    def visit(path, fd, depth):
        nonlocal visited, skipped, errors, limited
        with os.scandir(fd if anchored else path) as entries:
            for entry in entries:
                if cancel():
                    raise InterruptedError("Folder discovery cancelled.")
                if visited >= limit or len(files) >= max_files:
                    limited = True
                    return
                visited += 1
                if entry.name.startswith(".") or entry.is_symlink():
                    skipped += 1
                    continue
                child = path / entry.name
                try:
                    info = entry.stat(follow_symlinks=False)
                    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        skipped += 1
                        continue
                    if not anchored and child.resolve() != child:
                        skipped += 1
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        if depth >= 32:
                            limited = True
                            continue
                        sub = os.open(entry.name, directory_flags, dir_fd=fd) if anchored else None
                        try:
                            visit(child, sub, depth + 1)
                        finally:
                            if sub is not None:
                                os.close(sub)
                        continue
                    ext = child.suffix[1:].casefold()
                    if not stat.S_ISREG(info.st_mode) or ext not in EXTENSIONS:
                        skipped += 1
                        continue
                    hint = "Filename extension only"
                    if ext in ("csv", "tsv"):
                        if anchored:
                            handle = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                            with os.fdopen(handle, "rb") as stream:
                                if not stat.S_ISREG(os.fstat(handle).st_mode):
                                    skipped += 1
                                    continue
                                hint = table_hint(stream)
                        else:
                            with child.open("rb") as stream:
                                hint = table_hint(stream)
                    files.append((str(child.relative_to(root)), EXTENSIONS[ext], hint))
                except InterruptedError:
                    raise
                except (OSError, RuntimeError):
                    errors += 1
    fd = os.open(root, directory_flags) if anchored else None
    try:
        visit(root, fd, 0)
    finally:
        if fd is not None:
            os.close(fd)
    return sorted(files), limited, skipped, errors


def describe(result):
    files, limited, skipped, errors = result
    lines = [f"{len(files)} local candidates for review. Skipped entries: {skipped}. Read errors: {errors}."]
    if limited:
        lines.append("Partial inventory. Select a smaller subfolder to inspect more.")
    for name, family, hint in files:
        ext = Path(name).suffix[1:].casefold()
        route = ("Direct import candidate" if ext in DIRECT else "Requires review" if ext in REVIEW
                 else "Unsupported by this import workflow")
        if ext in ("rd3", "rad"):
            route = "Review matched original pair via Process GPR profiles"
        lines.append(f"{route} · {name!r} — {family}. {hint}.")
    lines.append("To inspect a table, type “Review interval table”. Confirm its source before import.")
    return "\n".join(lines)
