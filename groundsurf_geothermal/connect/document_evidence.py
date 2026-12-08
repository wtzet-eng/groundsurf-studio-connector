"""Bounded original document evidence and explicitly reviewed interval transcriptions."""

import base64
import hashlib
import json
import math
import re
import time
from pathlib import Path
from datetime import datetime, timezone

MAX_DOC = 8 * 1024**2
MAX_TEXT = 200000
MAX_ROWS = 500
NAMES = {"document.pdf", "document.jpg", "document.png"}
SCHEMA = "groundsurf-document/1"
LINE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*[-–—]\s*(\d+(?:[.,]\d+)?)\s+m\s+(.{1,500})$")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def read_original(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_DOC:
        raise ValueError("Choose a local document no larger than 8 MiB.")
    with path.open("rb") as f:
        raw = f.read(MAX_DOC + 1)
    name = {".pdf": "document.pdf", ".jpg": "document.jpg", ".jpeg": "document.jpg",
            ".png": "document.png"}.get(path.suffix.lower())
    check_original(name, raw)
    return name, raw


def check_original(name, raw):
    if not 0 < len(raw) <= MAX_DOC:
        raise ValueError("Document exceeds the size limit.")
    valid = (
        (name == "document.pdf" and raw.startswith(b"%PDF-"))
        or (name == "document.jpg" and raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9"))
        or (name == "document.png" and raw.startswith(b"\x89PNG\r\n\x1a\n"))
    )
    if not valid:
        raise ValueError("Unsupported original document format.")


def make(name, raw, source=None, borehole=None, association="unverified"):
    check_original(name, raw)
    source = source or {}
    if source.get("sha256") and source["sha256"] != digest(raw):
        raise ValueError("Original document checksum mismatch.")
    return dict(schema=SCHEMA, sha256=digest(raw), name=name, source=source,
                borehole=borehole, association=association, pages=[], candidates=[],
                reviewed=[], reviewer=None, reviewed_at=None, method="not extracted",
                limitations=["Original document retained. No inferred collar elevation, datum or depth convention."])


def extract_text(path, cancel=lambda: False, expected_sha=None):
    """Optional local Poppler, fixed executable/arguments; no shell or remote AI."""
    from qgis.PyQt.QtCore import QProcess
    from shutil import which

    tool = which("pdftotext")
    if not tool:
        raise ValueError("Optional pdftotext is unavailable. Review the original manually.")
    name, raw = read_original(path)
    if expected_sha and digest(raw) != expected_sha:
        raise ValueError("Original document changed before extraction.")
    if name != "document.pdf":
        raise ValueError("Scanned images require manual transcription or optional OCR.")
    process = QProcess()
    process.setProgram(tool)
    process.setArguments(["-f", "1", "-l", "10", "-layout", "-enc", "UTF-8",
                          str(Path(path).resolve()), "-"])
    process.start()
    data = bytearray()
    deadline = time.monotonic() + 15
    try:
        if not process.waitForStarted(2000):
            raise ValueError("Local PDF text extractor could not start.")
        while True:
            if cancel():
                raise InterruptedError("Extraction cancelled.")
            process.waitForReadyRead(100)
            data.extend(bytes(process.readAllStandardOutput()))
            process.readAllStandardError()
            if len(data) > MAX_TEXT or time.monotonic() > deadline:
                raise ValueError("PDF extraction exceeded the local limit.")
            if process.state() == QProcess.ProcessState.NotRunning:
                break
        if process.exitStatus() != QProcess.ExitStatus.NormalExit or process.exitCode() != 0:
            raise ValueError("PDF text extraction failed; retain the original document.")
    finally:
        if process.state() != QProcess.ProcessState.NotRunning:
            process.kill()
            process.waitForFinished(1000)
    if expected_sha and digest(read_original(path)[1]) != expected_sha:
        raise ValueError("Original document changed during extraction.")
    return data.decode("utf-8", errors="strict").split("\f")[:10]


def propose(meta, pages):
    meta = json.loads(json.dumps(meta))
    if len(pages) > 10 or sum(len(p) for p in pages) > MAX_TEXT:
        raise ValueError("Text extraction exceeds the page or character limit.")
    meta["pages"] = pages
    meta["method"] = "local PDF text / explicit metre intervals"
    rows = []
    for n, page in enumerate(pages, 1):
        for line in page.splitlines():
            m = LINE.fullmatch(line)
            if m and len(rows) < MAX_ROWS:
                if number(m[2]) <= number(m[1]):
                    if "Reversed or zero-length candidate remains in original page text." not in meta["limitations"]:
                        meta["limitations"].append("Reversed or zero-length candidate remains in original page text.")
                    continue
                rows.append(dict(page=n, top=m[1], base=m[2], unit="m",
                                 description=m[3], source=line.strip()))
    meta["candidates"] = rows
    return meta


def number(value):
    if not isinstance(value, str) or len(value) > 32 or not re.fullmatch(r"\d+(?:[.,]\d+)?", value):
        raise ValueError("Depth must be a non-negative decimal with explicit metre units.")
    n = float(value.replace(",", "."))
    if not math.isfinite(n):
        raise ValueError("Invalid depth.")
    return n


def validate_rows(rows):
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise ValueError("Too many geological observations.")
    warnings = []
    depths = []
    for r in rows:
        if not isinstance(r, dict) or set(r) != {"page", "top", "base", "unit", "description", "source"}:
            raise ValueError("Unexpected observation fields.")
        if type(r["page"]) is not int or not 1 <= r["page"] <= 10000 or r["unit"] != "m":
            raise ValueError("A page and explicit metre units are required.")
        if any(not isinstance(r[k], str) or not r[k].strip() or len(r[k]) > 1000
               for k in ("description", "source")):
            raise ValueError("Original description and source passage/region are required.")
        top, base = number(r["top"]), number(r["base"])
        if base <= top:
            raise ValueError("Interval base must exceed top; review the original.")
        depths.append((top, base))
    for (_, base), (top, _) in zip(sorted(depths), sorted(depths)[1:]):
        if top < base:
            warnings.append("Overlapping reported intervals; review original boundaries.")
        elif top > base:
            warnings.append("Gap in reported intervals; no material inferred.")
    return sorted(set(warnings))


def review(meta, rows, reviewer):
    if not reviewer.strip() or len(reviewer) > 160 or not rows:
        raise ValueError("A reviewer and at least one observation are required.")
    warnings = validate_rows(rows)
    result = json.loads(json.dumps(meta))
    result.update(reviewed=rows, reviewer=reviewer.strip(), reviewed_at=now())
    result["limitations"] = sorted(set(result["limitations"] + warnings))
    return result


def validate(meta, name, raw):
    check_original(name, raw)
    if not isinstance(meta, dict) or meta.get("schema") != SCHEMA or meta.get("name") != name:
        raise ValueError("Unexpected document metadata.")
    if meta.get("sha256") != digest(raw):
        raise ValueError("Document checksum mismatch.")
    source = meta.get("source")
    if not isinstance(source, dict) or len(json.dumps(source)) > 16000:
        raise ValueError("Invalid source metadata.")
    if source.get("sha256") and source["sha256"] != meta["sha256"]:
        raise ValueError("Source document checksum mismatch.")
    if meta.get("association") not in ("unverified", "published link"):
        raise ValueError("Unknown document association.")
    ident = meta.get("borehole")
    if ident is not None and (not isinstance(ident, str) or not ident.strip() or len(ident) > 160):
        raise ValueError("Invalid borehole identifier.")
    if meta["association"] == "published link":
        from .berlin_profiles import profile_url
        if not ident or not profile_url(source.get("source_url")):
            raise ValueError("Published document association requires a recognised link and borehole ID.")
    pages = meta.get("pages")
    if not isinstance(pages, list) or len(pages) > 10 or any(not isinstance(p, str) for p in pages):
        raise ValueError("Invalid extracted pages.")
    if sum(map(len, pages)) > MAX_TEXT:
        raise ValueError("Extracted text exceeds local limit.")
    candidates = meta.get("candidates")
    validate_rows(candidates)
    for r in candidates:
        if r["page"] > len(pages) or r["source"] not in pages[r["page"] - 1]:
            raise ValueError("Candidate has no matching source text.")
    reviewed = meta.get("reviewed")
    validate_rows(reviewed)
    if reviewed and (not isinstance(meta.get("reviewer"), str) or not meta["reviewer"].strip()
                     or len(meta["reviewer"]) > 160 or not isinstance(meta.get("reviewed_at"), str)):
        raise ValueError("Missing human review record.")
    limits = meta.get("limitations")
    if not isinstance(limits, list) or len(limits) > 30 or any(
        not isinstance(x, str) or len(x) > 1000 for x in limits
    ):
        raise ValueError("Invalid scientific limitations.")
    return meta


def pack(name, raw, meta):
    validate(meta, name, raw)
    payload = json.dumps(meta, ensure_ascii=True, allow_nan=False).encode()
    if len(payload) > 2 * 1024**2:
        raise ValueError("Document metadata exceeds the local limit.")
    return json.dumps(dict(version=1, members=[
        dict(path=name, bytes=base64.b64encode(raw).decode()),
        dict(path="document.json", bytes=base64.b64encode(payload).decode()),
    ]), separators=(",", ":")).encode()
