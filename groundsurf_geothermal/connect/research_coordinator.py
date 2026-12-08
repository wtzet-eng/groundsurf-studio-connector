"""Local, time-limited observations. A successful sample never promotes a method."""

import json
import time

from .resource_registry import identity


def candidate_identity(r):
    """A direct ArcGIS layer URL identifies its layer even before capabilities inspection."""
    suffix = r["endpoint"].rstrip("/").rsplit("/", 1)[-1]
    if r["protocol"] == "ArcGIS" and not r["layer"] and suffix.isdecimal():
        return identity(dict(r, layer=suffix))
    return identity(r)


class ResearchCoordinator:
    def __init__(self, db, role, bounds):
        self.db = db
        self.role = role
        self.area = json.dumps(list(map(float, bounds)), separators=(",", ":"))
        db.execute(
            "CREATE TABLE IF NOT EXISTS research_trials("
            "area TEXT, role TEXT, key TEXT, kind TEXT, detail TEXT, observed REAL, "
            "PRIMARY KEY(area,role,key,kind))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS research_models (model TEXT PRIMARY KEY, seconds REAL, samples INTEGER)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS method_comparisons("
            "area TEXT, role TEXT, observations TEXT, observed REAL)"
        )
        with db:
            db.execute(
                "DELETE FROM method_comparisons WHERE observed<?", (time.time() - 30 * 86400,)
            )
            db.execute(
                "DELETE FROM method_comparisons WHERE rowid IN (SELECT rowid FROM method_comparisons "
                "ORDER BY rowid DESC LIMIT -1 OFFSET 250)"
            )
            db.execute("DELETE FROM research_trials WHERE observed<?", (time.time() - 30 * 86400,))
            db.execute(
                "DELETE FROM research_trials WHERE rowid IN (SELECT rowid FROM research_trials "
                "ORDER BY observed DESC LIMIT -1 OFFSET 1000)"
            )

    def remember(self, key, kind, detail):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO research_trials VALUES(?,?,?,?,?,?)",
                (self.area, self.role, key, kind, json.dumps(detail), time.time()),
            )

    def recent(self, kind, age):
        return {
            key: json.loads(value)
            for key, value in self.db.execute(
                "SELECT key,detail FROM research_trials WHERE area=? AND role=? AND kind=? AND observed>?",
                (self.area, self.role, kind, time.time() - age),
            )
        }

    def assess(self, candidate, row, seconds, requests, gap):
        sample = row.get("sample") or {}
        detail = dict(
            resource=identity(row["resource"]),
            status=row["status"],
            title=candidate["title"][:100],
            sample_kind=sample.get("kind"),
            count=sample.get("count"),
            gap=gap,
            seconds=round(seconds, 2),
            requests=requests,
            publisher=candidate["publisher"],
            licence=row["resource"].get("licence", ""),
        )
        self.remember(candidate_identity(candidate), "inspection", detail)
        return detail

    def latency(self, model):
        if model:
            row = self.db.execute(
                "SELECT seconds FROM research_models WHERE model=?", (model,)
            ).fetchone()
            return row[0] if row else None

    def observe(self, model, seconds):
        if model:
            with self.db:
                self.db.execute(
                    "INSERT INTO research_models VALUES(?,?,1) ON CONFLICT(model) DO UPDATE "
                    "SET seconds=(seconds+excluded.seconds)/2,samples=samples+1",
                    (model, seconds),
                )

    def save_comparison(self, observed, existing):
        """Keep each reassessment separate. Retain the reviewed method until human review."""
        with self.db:
            self.db.execute(
                "INSERT INTO method_comparisons VALUES(?,?,?,?)",
                (
                    self.area,
                    self.role,
                    json.dumps({"reviewed": sorted(existing), "trials": observed}),
                    time.time(),
                ),
            )

    def recent_comparisons(self):
        return [
            (role, json.loads(data))
            for role, data in self.db.execute(
                "SELECT role,observations FROM method_comparisons WHERE area=? ORDER BY rowid DESC LIMIT 5",
                (self.area,),
            )
        ]

    def reassessment_due(self):
        last = self.db.execute(
            "SELECT MAX(observed) FROM method_comparisons WHERE area=? AND role=?",
            (self.area, self.role),
        ).fetchone()[0]
        if last and time.time() - last < 86400:
            return False
        return any(
            trial["gap"] != "none" for trial in self.recent("inspection", 30 * 86400).values()
        )


def review_categories(folder, plan, groups, bounds, cancel, review=None):
    """Give each selected category one turn before deeper research. Scoped to three services."""
    from contextlib import closing
    from .resource_registry import connect, inspect_cached
    from .research_review import review_sources, shortlist
    from .research_refinement import gap_summary
    from .research_http import research_budget

    if review is None:

        def review(rows, rectangle, term, stopped):
            return review_sources(
                rows, rectangle, term, stopped, inspect=lambda r, c: inspect_cached(folder, r, c)
            )

    result = {}
    inspected = 0
    with closing(connect(folder)) as db, research_budget() as traffic:
        for role, term in plan:
            if cancel():
                raise InterruptedError("Review cancelled.")
            candidates = shortlist(groups[role]["rows"], term)
            result[role] = dict(samples=[], state="No candidate returned")
            if not candidates:
                continue
            if inspected >= 3:
                result[role]["state"] = "Awaiting inspection"
                continue
            start = time.monotonic()
            calls = traffic["requests"]
            inspected += 1
            try:
                row = review(candidates[:1], bounds, term, cancel)[0]
            except InterruptedError:
                raise
            except (ValueError, RuntimeError, OSError, TypeError, KeyError, IndexError):
                result[role]["state"] = "Inspection incomplete"
                continue
            gap = gap_summary(role, [row])["gap"]
            ResearchCoordinator(db, role, bounds).assess(
                candidates[0], row, time.monotonic() - start, traffic["requests"] - calls, gap
            )
            result[role] = dict(
                samples=[row] if row["status"] == "sampled" else [],
                state=row["status"] + " · " + gap.replace("_", " "),
            )
    return result
