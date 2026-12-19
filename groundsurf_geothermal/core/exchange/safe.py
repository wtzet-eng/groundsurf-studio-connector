"""Bounded file input, inert JSON and same-directory atomic commits."""
import math
import ntpath
import os
from pathlib import Path, PureWindowsPath
import stat
import tempfile
import uuid
from hashlib import sha256
from ..contracts import read_record, text

MB = 1024 ** 2
MAX_SOURCE = 16 * MB
MAX_CASE = 48 * MB


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def checksum(raw):
    return sha256(raw).hexdigest()


def ident(s):
    require(type(s) is str and len(s) == 36 and str(uuid.UUID(s)) == s, "Invalid investigation or operation ID.")
    return s


def label(s, limit=500):
    text(s, limit)
    require(not any(c in s for c in '\x7f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069'),
            "Display control characters are not allowed.")
    return s


def decode(raw, limit=MAX_SOURCE):
    require(type(raw) is bytes and 0 < len(raw) <= limit, "File size is outside this review profile.")
    try:
        # Force UTF-8. Cap parsed depth and size, including inside native envelopes.
        require(raw.count(b',') + raw.count(b'{') + raw.count(b'[') < 400000, 'Document is too complex.')
        obj = read_record(raw.decode('utf8'), limit=limit)
        require(type(obj) is dict, "Expected a JSON object.")
        stack = [(obj, 0)]
        budget = 300000
        while stack:
            v, depth = stack.pop()
            budget -= 1
            require(depth <= 36 and budget >= 0, "Record is too large or deeply nested.")
            if isinstance(v, dict):
                require(len(v) <= 8192, "Too many object keys.")
                for k, item in v.items():
                    label(k, 512)
                    stack.append((item, depth + 1))
            elif isinstance(v, list):
                require(len(v) <= 100000, "Too many array items.")
                stack.extend((item, depth+1) for item in v)
            elif isinstance(v, str):
                v.encode("utf8")
            elif type(v) is float:
                require(math.isfinite(v), "Invalid number.")
            elif type(v) is int:
                require(abs(v) <= 2**53-1, "Integer is outside the interoperable range.")
        return obj
    except (RecursionError, UnicodeError, OverflowError) as exc:
        raise ValueError("Invalid UTF-8 or JSON structure.") from exc


def local(path):
    name = str(path)
    require(not name.startswith(('\\\\', '//')) and '\0' not in name, "Use a local file.")
    # GetFullPathNameW can map a reserved leaf to a device, losing the original name.
    original = PureWindowsPath(str(name))
    require(not original.drive.startswith('\\') and not (original.drive and not original.root),
          'Use a local file with an unambiguous drive.')
    for part in original.parts:
        if part in (original.anchor,'..'):
            continue
        require(not (ntpath.isreserved(part) if hasattr(ntpath,'isreserved') else PureWindowsPath(part).is_reserved())
              and not part.endswith((' ', '.')) and
              not any(c in '<>:"|?*' or ord(c)<32 for c in part), 'Reserved or ambiguous file name.')
    p = Path(os.path.abspath(name))
    require(not str(p).startswith(('\\\\', '//')), 'Use a local file.')
    for part in p.parts[1:]:
        # Keep Windows filename rules even while preparing a handoff on another OS.
        reserved = (ntpath.isreserved(part) if hasattr(ntpath,'isreserved')
                    else PureWindowsPath(part).is_reserved())
        require(not reserved and not any(c in '<>:"|?*' or ord(c)<32 for c in part)
                and not part.endswith((' ', '.')), "Reserved or ambiguous file name.")
    for item in (*reversed(p.parents), p):
        require(not item.is_symlink() and not getattr(item, 'is_junction', lambda: False)(),
                "Linked files or directories are not supported.")
    return p


def read(path, limit=MAX_SOURCE):
    p = local(path)
    info = p.stat()
    require(stat.S_ISREG(info.st_mode) and info.st_size <= limit, "Select a bounded regular file.")
    with open(p, 'rb', opener=lambda n, flags: os.open(n, flags | getattr(os, 'O_NOFOLLOW', 0) |
                                                       getattr(os, 'O_NONBLOCK', 0))) as f:
        require(os.path.samestat(info, os.fstat(f.fileno())), "File changed during selection.")
        raw = f.read(limit + 1)
    require(len(raw) == info.st_size, "File size changed during review.")
    return raw


def write(path, data, previous=None):
    """New exports never clobber files. Updating a saved case checks its last digest."""
    p = local(path)
    require(p.parent.is_dir(), "Choose an existing folder.")
    require(p.suffix.lower() in {'.csv', '.json', '.gscase', '.gstransfer', '.gsinvestigation'},
            "Choose a supported data file extension.")
    if previous is None:
        require(not p.exists(), "Use a new name. Connector preserves existing files.")
    fd, temp = tempfile.mkstemp(prefix='.connector-', suffix='.tmp', dir=p.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if previous is None:
            if os.name == 'nt':
                os.rename(temp, p)
            else:
                os.link(temp, p)
        else:
            require(p.suffix.lower() == '.gscase' and checksum(read(p, MAX_CASE)) == previous,
                    "Saved case changed on disk. Save a new copy.")
            os.replace(temp, p)
    finally:
        Path(temp).unlink(missing_ok=True)
