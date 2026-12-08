"""Local catalogue metadata. Imported definitions always need a fresh service review."""

import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time

from .resource_research import PROTOCOLS, STATES, now
from .research_http import endpoint

KEYS = {"title", "publisher", "endpoint", "protocol", "licence", "layer", "country"}
FIELDS = {
    "identifier",
    "coordinate",
    "ground_elevation",
    "drilling_depth",
    "depth_to_bedrock",
    "description",
    "observation_date",
}


def validate(r):
    if not isinstance(r, dict) or set(r) != KEYS or any(not isinstance(v, str) for v in r.values()):
        raise ValueError("Unexpected resource definition fields.")
    endpoint(r["endpoint"])
    if (
        r["protocol"] not in PROTOCOLS
        or not r["title"]
        or not r["publisher"]
        or any(len(r[k]) > 200 for k in ("title", "publisher", "layer"))
        or len(r["licence"]) > 500
        or not re.fullmatch(r"(?:[A-Z]{2})?", r["country"])
        or not re.fullmatch(r"[\w.:-]{1,200}", r["layer"])
    ):
        raise ValueError("Invalid service, layer or publishing information.")
    return r


def identity(r):
    return hashlib.sha256(
        json.dumps([r[k] for k in ("endpoint", "protocol", "layer")]).encode()
    ).hexdigest()[:24]


def connect(folder):
    path = Path(folder)
    path.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path / "resources.sqlite", timeout=4)
    db.execute(
        "CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, definition TEXT, "
        "state TEXT, checked REAL, history TEXT)"
    )
    db.execute("CREATE TABLE IF NOT EXISTS metadata(id TEXT PRIMARY KEY, fetched REAL, value TEXT)")
    db.execute(
        "CREATE TABLE IF NOT EXISTS source_revisions(id TEXT, definition TEXT, archived REAL)"
    )
    return db


def remember(db, r, state):
    validate(r)
    if state not in STATES:
        raise ValueError("Unknown resource state.")
    key = identity(r)
    with db:
        old = db.execute("SELECT history, definition FROM sources WHERE id=?", (key,)).fetchone()
        history = json.loads(old[0])[-15:] if old else []
        if old and json.loads(old[1]) != r:
            db.execute("INSERT INTO source_revisions VALUES (?,?,?)", (key, old[1], time.time()))
            db.execute(
                "DELETE FROM source_revisions WHERE id=? AND rowid NOT IN "
                "(SELECT rowid FROM source_revisions WHERE id=? ORDER BY rowid DESC LIMIT 10)",
                (key, key),
            )
        history.append({"state": state, "date": now()})
        db.execute(
            "INSERT OR REPLACE INTO sources VALUES (?,?,?,?,?)",
            (key, json.dumps(r), state, time.time(), json.dumps(history)),
        )


def sources(db):
    with db:
        db.execute(
            "UPDATE sources SET state='requires revalidation' WHERE state='verified' AND checked<?",
            (time.time() - 30 * 86400,),
        )
    return [
        (json.loads(r), s)
        for r, s in db.execute(
            "SELECT definition,state FROM sources ORDER BY checked DESC LIMIT 250"
        )
    ]


def inspect_cached(folder, r, cancel):
    from .resource_research import inspect_service
    from contextlib import closing

    key = r["protocol"] + " " + r["endpoint"]
    with closing(connect(folder)) as db:
        row = db.execute(
            "SELECT value FROM metadata WHERE id=? AND fetched>?",
            (
                key,
                time.time() - 86400,
            ),
        ).fetchone()
        if row:
            return json.loads(row[0])
        value = inspect_service(r, cancel)
        with db:
            db.execute("DELETE FROM metadata WHERE fetched<?", (time.time() - 86400,))
            db.execute(
                "INSERT OR REPLACE INTO metadata VALUES (?,?,?)",
                (key, time.time(), json.dumps(value)),
            )
            db.execute(
                "DELETE FROM metadata WHERE id NOT IN (SELECT id FROM metadata ORDER BY fetched DESC LIMIT 60)"
            )
        return value


def export_definitions(db, path):
    reviewed = [r for r, state in sources(db) if state == "verified"]
    if not reviewed:
        raise ValueError("No verified resources to export.")
    Path(path).write_text(
        json.dumps({"version": 1, "resources": reviewed}, ensure_ascii=False, indent=2),
        encoding="utf8",
    )


def import_definitions(db, path):
    with Path(path).open("rb") as f:
        raw = f.read(256001)
    if len(raw) > 256000:
        raise ValueError("Definition package exceeds 256 KB.")
    d = json.loads(raw)
    if (
        not isinstance(d, dict)
        or set(d) != {"version", "resources"}
        or type(d["version"]) is not int
        or d["version"] != 1
        or not isinstance(d["resources"], list)
        or not 1 <= len(d["resources"]) <= 100
    ):
        raise ValueError("Unsupported resource package.")
    checked = [validate(r) for r in d["resources"]]
    with db:
        for r in checked:
            db.execute(
                "INSERT OR IGNORE INTO sources VALUES (?,?,?,?,?)",
                (identity(r), json.dumps(r), "awaiting review", time.time(), "[]"),
            )
    return len(checked)


def revisions(db, r):
    return [
        validate(json.loads(row[0]))
        for row in db.execute(
            "SELECT definition FROM source_revisions WHERE id=? ORDER BY rowid DESC LIMIT 10",
            (identity(r),),
        )
    ]
