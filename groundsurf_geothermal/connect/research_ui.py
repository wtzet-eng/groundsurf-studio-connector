"""Contextual scientific research workflow. All network work uses cancellable QGIS tasks."""

from contextlib import closing
from pathlib import Path
from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform
from qgis.PyQt.QtWidgets import QFileDialog, QInputDialog
from . import resource_registry as registry
from .resource_research import search_resources, obtain, save_evidence, clean, resource, PROTOCOLS, canadian_area
from .context import snapshot
from . import dov_profiles


def choose(d, title, labels, default=0):
    if not labels:
        return None
    value, ok = QInputDialog.getItem(d, title, title, labels, default, False)
    return labels.index(value) if ok and value in labels else None


class Research:
    def __init__(self, dock):
        self.d = dock
        self.folder = Path(QgsApplication.qgisSettingsDirPath()) / "scientific-resources"

    def guided(self, roles, preplanned=False, extra=None):
        """Default entry: requested data types, not catalogue or protocol choices."""
        from .guided_discovery import query_plan, label
        from .international_discovery import federated, approval_text
        from .inference import local_plan, cloud_plan

        d = self.d
        if d.job or d.running or d.waiting:
            return
        try:
            geom, crs, _ = d.connect.area()
            self.key = snapshot(d.connect)[2]
            rect = QgsCoordinateTransform(
                crs, QgsCoordinateReferenceSystem("EPSG:4326"), d.project
            ).transformBoundingBox(geom.boundingBox())
            self.bounds = [rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()]
            plan = query_plan(roles, self.bounds)
            if not plan:
                return

            from .adaptive_research import recalled
            from .research_coordinator import ResearchCoordinator

            with closing(registry.connect(self.folder)) as db:
                remembered = [(key, r) for key, _ in plan for r in recalled(db, key, self.bounds)]
                reassess = any(
                    ResearchCoordinator(db, key, self.bounds).reassessment_due()
                    for key, _ in remembered
                )
            if remembered:
                choices = ["Reassess regional sources and look for alternatives"] + [
                    f"{label(key)} · {r['title']} · {r['publisher']}" for key, r in remembered
                ]
                choice = choose(
                    d,
                    "Reuse a reviewed regional source or continue discovery",
                    choices,
                    default=0 if reassess or len(plan) > 1 else 1,
                )
                if choice is None:
                    return
                if choice:
                    self.inspect(remembered[choice - 1][1])
                    return

            def search(suggested=None):
                if snapshot(d.connect)[2] != self.key:
                    d.say("Area changed; start a new search.")
                    return
                queries = list(plan)
                if suggested:
                    key, phrase = suggested
                    if key in roles and phrase.casefold() != dict(plan)[key].casefold():
                        queries.append((key, phrase))
                descriptions = "\n".join(f"{label(k)}: {term}" for k, term in queries)
                if not d.ask(
                    "Find additional data?",
                    "Search the following scientific catalogues?\n"
                    + approval_text(queries, self.bounds)
                    + f"\n{descriptions}\nWGS84 {self.bounds}",
                ):
                    return
                d.say("Searching for selected data types…")

                def found(groups):
                    if snapshot(d.connect)[2] != self.key:
                        d.say("Area changed; results are not applied.")
                        return
                    for key, group in groups.items():
                        d.say(
                            f"{label(key)} · {len(group['rows'])} candidate sources. "
                            "Local coverage and scientific meaning still need checking."
                        )
                        for note in group["notes"]:
                            d.say(note)
                        for lead in group.get("leads", []):
                            details = [lead.get("contentHint"), "Published licence: " + (lead.get("declaredLicence") or "unknown")]
                            if lead.get("version"):
                                details.append("Publisher version: " + lead["version"])
                            details.extend("Associated document: " + url for url in lead.get("documents", []))
                            details.extend("Related DOI: " + item for item in lead.get("relatedRecords", []))
                            d.say("Catalogue reference · " + lead["title"] + " · " +
                                  lead["publisher"] + " · " + lead["catalogue"] +
                                  "\n" + (lead["landing"] or "No safe dataset link available") +
                                  "\n" + "\n".join(filter(None, details)) + "\nMetadata only; local coverage, original files and rights require review.")
                    if len(plan) > 1 and self.category_review(plan, groups):
                        return
                    available = [(key, group) for key, group in groups.items() if group["rows"]]
                    if not available:
                        from .research_refinement import gap_summary

                        key, term = plan[0]
                        d.say("No initial candidates returned for the selected data.")
                        if not self.adaptive(key, term, []):
                            self.refine(key, term, [], [], gap_summary(key, []))
                        return
                    idx = (
                        0
                        if len(available) == 1
                        else choose(
                            d,
                            "Choose data to inspect",
                            [
                                f"{label(key)} · {len(group['rows'])} candidates"
                                for key, group in available
                            ],
                        )
                    )
                    if idx is None:
                        return
                    key, group = available[idx]
                    if key in ("terrain", "imagery"):
                        d.say(
                            "A catalogue map or vector layer is not a numerical terrain grid or aerial raster. "
                            "Review the format before use."
                        )
                    terms = next(term for role, term in plan if role == key)
                    if not self.adaptive(key, terms, group["rows"]):
                        self.review(group["rows"], terms, role=key)

                d.start_job(
                    "Find available scientific data",
                    lambda cancel: federated(queries, self.bounds, cancel),
                    found,
                )

            if preplanned:
                search(extra)
                return
            kind = d.provider.currentText()
            model = d.models.get(kind)
            port = d.ports.get(kind)
            if not d.connect.ai_assisted.isChecked() or not d.ai_ready() or d.ai_search_failed:
                search()
                return
            # Retain every category-specific deterministic search. AI can suggest one extra query.
            key, term = plan[0]
            requirements = d.prompt.text().strip()[:800]
            content = f"Suggest one scientific catalogue search phrase for {label(key)}. Existing term: {term}."
            if requirements:
                content += f" Additional requirements (advisory): {requirements}"
            if not port and not d.ask(
                "Use AI-assisted discovery?",
                f"Send this request to {kind}? No area coordinates are appended.\n{content}",
            ):
                search()
                return
            token = d.api_key

            def suggest(cancel):
                if cancel():
                    raise InterruptedError("Search cancelled.")
                return (
                    local_plan(kind, port, model, content, research=True)
                    if port
                    else cloud_plan(kind, model, token, content, research=True)
                )

            def fallback(error):
                if error != "Cancelled.":
                    d.ai_search_failed = True
                    d.say("AI search suggestion unavailable; continuing with standard search.")
                    search()

            d.start_job(
                "Suggest scientific search terms",
                suggest,
                lambda phrase: search((key, phrase)),
                fallback,
            )
        except (ValueError, OSError, RuntimeError) as exc:
            d.say(str(exc))

    def category_review(self, plan, groups):
        from .research_coordinator import review_categories
        from .research_review import shortlist
        from .guided_discovery import label

        d = self.d
        candidates = [(key, shortlist(groups[key]["rows"], term)) for key, term in plan]
        names = [
            f"{label(key)} · {rows[0]['publisher']} · {rows[0]['title']}"
            for key, rows in candidates
            if rows
        ][:3]
        if not names or not d.ask(
            "Review complementary evidence?",
            f"Send the selected rectangle {self.bounds} for one bounded sample per listed source?\n"
            + "\n".join(names),
        ):
            return False
        bounds = list(self.bounds)

        def completed(results):
            if snapshot(d.connect)[2] != self.key:
                d.say("Selection changed. Review a fresh sample for this area.")
                return
            choices = []
            actions = []
            for key, term in plan:
                item = results[key]
                d.say(f"{label(key)} · {item['state']}")
                if item["samples"]:
                    choices.append(f"Review acquisition · {label(key)}")
                    actions.append((key, term, item["samples"]))
                choices.append(f"Investigate further · {label(key)}")
                actions.append((key, term, []))
            idx = choose(d, "Available evidence and outstanding research", choices)
            if idx is None:
                return
            key, term, samples = actions[idx]
            if samples:
                self.review_recommendation(samples, term, ranked=True)
            elif not self.adaptive(key, term, groups[key]["rows"]):
                if groups[key]["rows"]:
                    self.review(groups[key]["rows"], term, role=key)
                else:
                    from .research_refinement import gap_summary

                    self.refine(key, term, [], [], gap_summary(key, []))

        d.start_job(
            "Checking complementary evidence",
            lambda c: review_categories(self.folder, plan, groups, bounds, c),
            completed,
        )
        return True

    def adaptive(self, role, terms, rows):
        from .adaptive_research import investigate
        from .inference import local_plan, cloud_plan
        from .research_review import report_lines

        d = self.d
        if not d.connect.ai_assisted.isChecked() or not d.ai_ready() or d.ai_search_failed:
            return False
        kind = d.provider.currentText()
        port, model, token = d.ports.get(kind), d.models.get(kind), d.api_key
        if not d.ask(
            "Investigate available evidence?",
            f"Allow up to five decisions by {kind} over three minutes? The model receives "
            "the category, published titles, publishers, DOI references, search terms and counts. "
            "Up to two catalogue searches (ArcGIS, ROR or DataCite), one related DOI lookup, "
            "one public website and three service inspections "
            f"may disclose the selected rectangle {self.bounds}. Each service may receive "
            "one bounded sample request. Online model calls may incur charges. "
            "Decline to review the initial candidates manually.",
        ):
            return False

        bounds = list(self.bounds)

        def decide(content):
            if port:
                return local_plan(kind, port, model, content, research="adaptive")
            return cloud_plan(kind, model, token, content, research="adaptive")

        def finished(out):
            d.say(out["reason"])
            if out["outcome"] == "cancelled":
                return
            if out["outcome"] in ("unavailable", "interrupted", "deadline"):
                d.ai_search_failed = True
            if snapshot(d.connect)[2] != self.key:
                d.say("Selection changed. Start a new investigation for this area.")
                return
            if any(event[0] == "reassessment" for event in out["history"]):
                d.say("Reassessment complete. The reviewed method remains available.")
            for lead in out["publications"]:
                if lead.get("institution"):
                    d.say(
                        f"Research institution · {lead['title']} · dataset coverage requires inspection."
                    )
                    continue
                d.say(
                    f"Published reference · {lead['title']} · {lead['publisher']} · DOI {lead['doi']}. "
                    "Local coverage unverified."
                )
            if out["results"]:
                d.say(report_lines(out["results"]))
            self.finish_review(
                out["rows"],
                [r for r in out["results"] if r["status"] == "sampled"],
                terms,
                ranked=True,
            )

        d.start_job(
            "Investigating scientific sources",
            lambda cancel: investigate(
                self.folder,
                role,
                terms,
                bounds,
                rows,
                decide,
                cancel,
                model_identity=f"{kind}/{model}",
            ),
            finished,
        )
        return True

    def start(self):
        d = self.d
        if d.job or d.running or d.waiting:
            return
        try:
            geom, crs, _ = d.connect.area()
            self.key = snapshot(d.connect)[2]
            rect = QgsCoordinateTransform(
                crs, QgsCoordinateReferenceSystem("EPSG:4326"), d.project
            ).transformBoundingBox(geom.boundingBox())
            self.bounds = [rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()]
            with closing(registry.connect(self.folder)) as db:
                saved = registry.sources(db)
            choices = [
                "Search public catalogues",
                "Research several candidate services",
            ] + (["Search Canadian open-data catalogue"] if canadian_area(self.bounds) else []) + (
                ["Suggest search terms with selected AI"]
                if d.provider.currentText() != "Manual"
                else []
            )
            choices += [
                "Inspect a known public service address",
                "Reviewed and imported resources",
                "Import definitions",
                "Export reviewed definitions",
                "Recent research history",
                "Restore an earlier source definition",
            ]
            i = choose(d, "Scientific resource discovery", choices)
            if i is None:
                return
            action = choices[i]
            if action == "Restore an earlier source definition":
                with closing(registry.connect(self.folder)) as db:
                    older = [r for current, _ in saved for r in registry.revisions(db, current)]
                    if not older:
                        d.say("No earlier source definitions are available.")
                        return
                    idx = choose(
                        d,
                        "Earlier definitions · most recent per source first",
                        [
                            f"{r['title']} · {r['publisher']} · {r['layer']} · {r['licence'][:80]}"
                            for r in older
                        ],
                    )
                    if idx is not None and d.ask(
                        "Restore this revision?",
                        "Keep the current revision in history and mark the restored definition for revalidation?",
                    ):
                        registry.remember(db, older[idx], "requires revalidation")
            elif action == "Recent research history":
                with closing(registry.connect(self.folder)) as db:
                    from .research_coordinator import ResearchCoordinator

                    for role, comparison in ResearchCoordinator(
                        db, "", self.bounds
                    ).recent_comparisons():
                        d.say(f"Reassessment · {role} · same selected rectangle")
                        for trial in comparison["trials"]:
                            d.say(
                                f"{trial['title']} · {trial['publisher']} · {trial['status']} · "
                                f"{trial['gap'].replace('_', ' ')} · {trial['requests']} requests "
                                f"in {trial['seconds']} s. Terms: {trial['licence'] or 'unconfirmed'}"
                            )
                    exists = db.execute(
                        "SELECT 1 FROM sqlite_master WHERE name='research_events'"
                    ).fetchone()
                    entries = (
                        db.execute(
                            "SELECT role,action,detail FROM research_events ORDER BY rowid DESC LIMIT 40"
                        ).fetchall()
                        if exists
                        else []
                    )
                d.say(
                    "\n".join(" · ".join(row) for row in reversed(entries))
                    or "No local research history yet."
                )
            elif action == "Import definitions":
                path, _ = QFileDialog.getOpenFileName(
                    d, "Select resource definitions", "", "JSON (*.json)"
                )
                if path and d.ask(
                    "Import definitions?",
                    "Store these local definitions for inspection? External definitions require fresh review.",
                ):
                    with closing(registry.connect(self.folder)) as db:
                        count = registry.import_definitions(db, path)
                    d.say(f"Reviewed {count} imported definitions. New entries await validation.")
            elif action == "Export reviewed definitions":
                path, _ = QFileDialog.getSaveFileName(
                    d, "Export reviewed definitions", "", "JSON (*.json)"
                )
                if path:
                    with closing(registry.connect(self.folder)) as db:
                        registry.export_definitions(db, path)
            elif action == "Reviewed and imported resources":
                if not saved:
                    d.say("No saved scientific resources yet.")
                    return
                idx = choose(
                    d,
                    "Choose a local resource",
                    [f"{r['title']} · {r['layer']} · {s}" for r, s in saved],
                )
                if idx is not None:
                    self.inspect(saved[idx][0])
            elif action == "Inspect a known public service address":
                url, ok = QInputDialog.getText(
                    d, "Public scientific service", "HTTPS service base address"
                )
                if not ok:
                    return
                idx = choose(d, "Service protocol", list(PROTOCOLS))
                if idx is not None:
                    title, ok = QInputDialog.getText(
                        d, "Source identity", "Dataset or institution name"
                    )
                    if ok and title.strip():
                        self.inspect(resource(title, title, url.strip(), PROTOCOLS[idx]))
            elif action in (
                "Search public catalogues",
                "Research several candidate services",
                "Search Canadian open-data catalogue",
            ):
                x, y = self.bounds[:2]
                default = (
                    "boringen"
                    if 2 < x < 6 and 50 < y < 52
                    else (
                        "otwory wiertnicze"
                        if 14 < x < 25 and 49 < y < 55
                        else "forages" if -5 < x < 8 and 42 < y < 51 else "borehole geology"
                    )
                )
                self.search(
                    default,
                    batch=action != "Search public catalogues",
                    canada=action == "Search Canadian open-data catalogue",
                )
            else:
                self.ai_terms()
        except (ValueError, OSError, RuntimeError) as exc:
            d.say(str(exc))

    def ai_terms(self):
        from .inference import local_plan, cloud_plan

        d = self.d
        kind = d.provider.currentText()
        model = d.models.get(kind)
        if (
            not model
            or (kind == "Ollama" and not d.ollama_local.isChecked())
            or (kind not in d.ports and kind != "ChatGPT" and not d.api_key)
        ):
            d.say("No configured research model. Manual catalogue search is available.")
            self.search("borehole geology")
            return
        content = d.prompt.text()[:1000]
        if not d.ask(
            "Suggest search terms?",
            f"Send only the following request to {kind}?\n{content}\nNo map coordinates or project summary are added.",
        ):
            return
        port = d.ports.get(kind)
        cid = d.account.currentData()
        key = d.api_key

        def suggest(_):
            if port:
                return local_plan(kind, port, model, content, research=True)
            token = d.accounts.access(cid) if kind == "ChatGPT" else key
            return cloud_plan(kind, model, token, content, research=True)

        d.start_job(
            "Suggest scientific search terms",
            suggest,
            self.search,
            lambda _: d.say("Manual catalogue search remains available."),
        )

    def search(self, terms, batch=False, canada=False):
        d = self.d
        terms, ok = QInputDialog.getText(
            d, "Search scientific resources", "Search terms (editable)", text=terms
        )
        if not ok or not terms.strip() or len(terms) > 200:
            return
        if not d.ask(
            "Search public catalogues?",
            (
                f"Send these terms (no coordinates) to the Government of Canada catalogue?\n{terms}"
                if canada
                else "Send these terms and the selected bounding rectangle to the public ArcGIS item catalogue?\n"
                f"{terms}\nWGS84 {self.bounds}"
            ),
        ):
            return
        from .research_review import ckan_resources

        d.say("Searching published resource descriptions…")

        def found(value):
            rows, status = value
            if canada:
                for item in status:
                    d.say(
                        f"{item['title']} · {item['publisher']} · formats: {', '.join(item['formats'])}"
                    )
                status = "Canadian catalogue metadata; local coverage unverified."
            d.say(f"What we found · {len(rows)} candidate services. {status}")
            if batch and rows:
                self.review(rows, terms)
                return
            idx = choose(
                d, "Choose a service to inspect", [f"{r['title']} · {r['publisher']}" for r in rows]
            )
            if idx is not None:
                self.inspect(rows[idx])

        d.start_job(
            "Search scientific resources",
            lambda cancel: (
                ckan_resources(terms, cancel)
                if canada
                else search_resources(self.bounds, terms, cancel)
            ),
            found,
        )

    def review(self, rows, terms, role=None):
        from .research_review import shortlist, review_sources, report_lines

        d = self.d
        candidates = shortlist(rows, terms)
        if snapshot(d.connect)[2] != self.key:
            d.say("Selection changed; start a new search.")
            return
        names = "\n".join(f"{r['title']} · {r['endpoint']}" for r in candidates)
        if not d.ask(
            "Review candidate services?",
            f"Inspect up to three listed services and send bounds {self.bounds} for one "
            f"sample each? Layer selection is lexical, not geological judgement.\n{names}",
        ):
            return

        def completed(results):
            d.say(report_lines(results))
            if snapshot(d.connect)[2] != self.key:
                d.say("Selection changed; research results are not applied.")
                return
            usable = [r for r in results if r["status"] == "sampled"]
            if role is not None:
                from .research_refinement import gap_summary

                summary = gap_summary(role, results)
                if summary["gap"] != "none":
                    self.refine(role, terms, rows, usable, summary)
                    return
            self.finish_review(rows, usable, terms)

        d.start_job(
            "Review scientific candidates",
            lambda cancel: review_sources(candidates, self.bounds, terms, cancel),
            completed,
        )

    def finish_review(self, rows, usable, terms, ranked=False):
        d = self.d
        if not usable:
            d.say("No suitable sample in this review. Inspect another advertised layer manually.")
            idx = choose(
                d, "Inspect a source manually", [f"{r['title']} · {r['publisher']}" for r in rows]
            )
            if idx is not None:
                self.inspect(rows[idx])
            return
        self.review_recommendation(usable, terms, ranked)

    def refine(self, role, terms, rows, usable, summary):
        """One optional follow-up after sample inspection; no recursive research."""
        from .research_refinement import next_phrase, prompt, follow_up
        from .research_review import review_sources, report_lines
        from .inference import local_plan, cloud_plan

        d = self.d
        d.say(
            "Scientific gap: "
            + summary["gap"].replace("_", " ")
            + ". Field names are hints, not verified measurements."
        )
        if not d.ask(
            "Look for more detailed scientific data?",
            "The initial samples do not establish the requested evidence. "
            "Try one alternative catalogue search? Earlier candidates remain available.",
        ):
            self.finish_review(rows, usable, terms)
            return

        def proceed(proposed=None):
            if snapshot(d.connect)[2] != self.key:
                d.say("Selection changed; start a new search.")
                return
            try:
                phrase = next_phrase(role, self.bounds, terms, proposed)
            except (ValueError, TypeError, RuntimeError):
                phrase = next_phrase(role, self.bounds, terms)
            if not phrase or not d.ask(
                "Review follow-up search?",
                f"Search the public catalogue once for: {phrase}\nWGS84 {self.bounds}",
            ):
                self.finish_review(rows, usable, terms)
                return

            def found(value):
                candidates, notes = value
                if snapshot(d.connect)[2] != self.key:
                    d.say("Selection changed; results not applied.")
                    return
                for note in notes:
                    d.say(note)
                if not candidates:
                    d.say("No new candidate services. Research limit reached.")
                    self.finish_review(rows, usable, terms)
                    return
                names = "\n".join(f"{r['title']} · {r['endpoint']}" for r in candidates)
                if not d.ask(
                    "Inspect additional sources?",
                    f"Inspect up to three new services and one sample each at {self.bounds}?\n{names}",
                ):
                    self.finish_review(rows, usable, terms)
                    return

                def completed(results):
                    if snapshot(d.connect)[2] != self.key:
                        d.say("Selection changed; results not applied.")
                        return
                    d.say(report_lines(results))
                    d.say("Research limit reached. Review available evidence.")
                    new = [r for r in results if r["status"] == "sampled"]
                    self.finish_review(rows + candidates, usable + new, phrase)

                d.start_job(
                    "Inspect related scientific resources",
                    lambda cancel: review_sources(candidates, self.bounds, phrase, cancel),
                    completed,
                    fallback_review,
                )

            def fallback_review(error):
                if error != "Cancelled.":
                    self.finish_review(rows, usable, terms)

            d.start_job(
                "Find related scientific resources",
                lambda cancel: follow_up(role, phrase, self.bounds, rows, cancel),
                found,
                fallback_review,
            )

        kind = d.provider.currentText()
        port = d.ports.get(kind)
        model = d.models.get(kind)
        if not d.connect.ai_assisted.isChecked() or not d.ai_ready() or d.ai_search_failed:
            proceed()
            return
        content = prompt(role, summary)
        if not port and not d.ask(
            "Refine the scientific search with AI?",
            f"Send this closed diagnostic summary to {kind}? No source values, URLs or "
            f"area coordinates are appended.\n{content}",
        ):
            proceed()
            return
        token = d.api_key

        def suggest(cancel):
            if cancel():
                raise InterruptedError("Research cancelled.")
            return (
                local_plan(kind, port, model, content, research=True)
                if port
                else cloud_plan(kind, model, token, content, research=True)
            )

        def failed(error):
            if error != "Cancelled.":
                d.ai_search_failed = True
                d.say("AI refinement unavailable; deterministic follow-up remains available.")
                proceed()

        d.start_job("Refine scientific search", suggest, proceed, failed)

    def review_recommendation(self, usable, terms, ranked=False):
        import json
        from .inference import local_plan, cloud_plan

        d = self.d
        from .guided_intelligence import eligible_samples
        before = len(usable)
        usable = eligible_samples(usable, terms)
        if len(usable) < before:
            d.say("Some sampled sources lack the field hints required by this observation request. "
                  "They remain available for separate manual inspection; suitability is unverified.")
        if not usable:
            d.say("No suitable observation schema in the sampled sources. Inspect another source manually.")
            return

        def select(recommended=0):
            if snapshot(d.connect)[2] != self.key:
                d.say("Selection changed; start a new search.")
                return
            if recommended and recommended <= len(usable):
                d.say("AI suggestion only: " + usable[recommended - 1]["resource"]["title"])
            labels = [r["resource"]["title"] + " · " + r["layer_title"] for r in usable]
            idx = choose(
                d,
                "Choose a sampled source for acquisition",
                labels,
                recommended - 1 if 1 <= recommended <= len(usable) else 0,
            )
            if idx is not None:
                row = usable[idx]
                self.sample(row["resource"], row["resource"]["licence"], assessment=row["sample"])

        kind = d.provider.currentText()
        model = d.models.get(kind)
        port = d.ports.get(kind)
        if (
            ranked
            or len(usable) == 1
            or len(usable) > 3
            or not d.ai_ready()
            or not d.connect.ai_assisted.isChecked()
            or d.ai_search_failed
        ):
            select()
            return
        # No URLs, source values, credentials or automatic area coordinates are sent.
        content = json.dumps(
            {
                "request_terms": terms,
                "candidates": [
                    {
                        "number": i,
                        "title": r["resource"]["title"],
                        "layer": r["layer_title"],
                        "fields": r["sample"].get("fields", [])[:12],
                        "kind": r["sample"]["kind"],
                    }
                    for i, r in enumerate(usable, 1)
                ],
            },
            ensure_ascii=False,
        )
        if not port and not d.ask(
            "Ask AI for a recommendation?",
            f"Send these bounded metadata summaries to {kind}? The recommendation cannot execute tools.\n{content}",
        ):
            select()
            return
        key = d.api_key

        def propose(cancel):
            if cancel():
                raise InterruptedError("Review cancelled.")
            value = (
                local_plan(kind, port, model, content, research="review")
                if port
                else cloud_plan(kind, model, key, content, research="review")
            )
            if value > len(usable):
                raise ValueError("AI selected a nonexistent candidate.")
            return value

        d.start_job(
            "Review sample metadata",
            propose,
            select,
            lambda error: select() if error != "Cancelled." else None,
        )

    def inspect(self, r):
        d = self.d
        if not d.ask(
            "Inspect public service?",
            f"Read service capabilities from {r['publisher']}?\n{r['endpoint']}",
        ):
            return

        def inspected(result):
            layers, rights, desc = result
            if not layers:
                d.say("The service returned no supported layers. Coverage remains uncertain.")
                return
            if r["layer"]:
                layers = [layer for layer in layers if layer[0] == r["layer"]]
            if not layers:
                d.say("Saved layer missing. Revalidation is required.")
                return
            i = choose(
                d, "Choose a layer or collection", [f"{title} · {key}" for key, title in layers]
            )
            if i is None:
                return
            key, title = layers[i]
            src = registry.validate(dict(r, layer=key, licence=clean(r["licence"] or rights, 500)))
            d.say(
                f"What we verified · {title} is advertised.\n"
                "What remains uncertain · meaning, local coverage and reuse conditions.\n"
                f"Published description: {clean(desc)}\nPublished terms: {rights or r['licence'] or 'unspecified'}"
            )
            if d.ask(
                "Inspect a local sample?",
                f"Send the approved bounding rectangle {self.bounds} to {src['publisher']}? "
                "Read up to three features or a 128-pixel map.",
            ):
                self.sample(src, rights)

        d.start_job(
            "Inspect public service",
            lambda cancel: registry.inspect_cached(self.folder, r, cancel),
            inspected,
        )

    def sample(self, r, rights, assessment=None):
        d = self.d

        def sampled(result):
            _, meta = result
            fields = ", ".join(meta["fields"]) or "map portrayal"
            d.say(
                f"What we verified · {meta['count'] if meta['count'] is not None else 'one map'} sampled. "
                f"Fields: {fields}."
            )
            scope = (
                "Acquire up to six DOV records and their published XML details for the rectangle "
                if dov_profiles.kind(r)
                else "Acquire up to 100 source features or a 512-pixel map for the bounding rectangle "
            )
            if not d.ask(
                "Approve scientific acquisition?",
                scope + f"from {r['publisher']} and open Studio?\n{r['title']} · {r['layer']}\n"
                f"Terms: {r['licence'] or rights or 'unconfirmed; review before redistribution'}.\n"
                "Original fields are retained. Depth meanings, vertical references and completeness require review.",
            ):
                return
            if snapshot(d.connect)[2] != self.key:
                d.say("Selection changed. Review the new area first.")
                return
            folder = d.connect.new_transfer_folder("Scientific-resource")

            def acquired(value):
                raw, meta = value
                save_evidence(folder, r, self.bounds, raw, meta)
                if snapshot(d.connect)[2] != self.key:
                    d.say(f"Selection changed; acquired evidence retained at {folder}.")
                    return
                d.say(
                    f"Validated {meta['count'] if meta['count'] is not None else 'one map'} "
                    f"from {r['publisher']}. Local evidence: {folder}"
                )
                if "details_acquired" in meta:
                    d.say(
                        f"{meta['details_acquired']} detailed records acquired; "
                        f"{meta['details_unresolved']} headers require review. "
                        "Original descriptions or CPT measurements retained; no inferred geology."
                    )
                if d.ask(
                    "Remember this source?",
                    "Save the reviewed service and layer for direct reuse? Future searches can run without AI.",
                ):
                    with closing(registry.connect(self.folder)) as db:
                        registry.remember(db, r, "verified")
                d.connect.open_studio_folder(folder)

            d.start_job(
                "Acquire scientific evidence",
                lambda cancel: obtain(r, self.bounds, False, cancel),
                acquired,
            )

        if assessment is not None:
            if snapshot(d.connect)[2] == self.key:
                sampled((None, assessment))
            else:
                d.say("Area changed. Review a fresh sample for the new selection.")
            return
        d.start_job(
            "Inspect scientific sample",
            lambda cancel: obtain(r, self.bounds, True, cancel),
            sampled,
        )
