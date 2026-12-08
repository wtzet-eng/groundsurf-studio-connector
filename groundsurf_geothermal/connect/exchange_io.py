"""Atomic passive exports; destination is always chosen by the local user."""
import os
from pathlib import Path
import tempfile


def atomic_write(path, raw):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Choose an original destination, not a symbolic link.")
    fd, name = tempfile.mkstemp(prefix=".gs-exchange-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
