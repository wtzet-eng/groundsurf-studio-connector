"""Bounded scientific research review. Metadata is evidence, not instructions."""

import re
from urllib.parse import urlsplit, parse_qsl
from .research_http import fetch, decode, endpoint
from .resource_research import (
    clean,
    resource,
    inspect_service,
    obtain,
    DOV,
    PGI,
    explicitly_non_terrestrial,
)
from .resource_registry import validate
from .dov_profiles import LITH

CANADA = "https://open.canada.ca/data/api/3/action/package_search"
MAX_REVIEW = 3


def ckan_resources(terms, cancel):
    """Return supported service candidates and metadata-only discoveries separately."""
    words = re.findall(r"[^\W\d_][\w-]{1,30}", terms, re.UNICODE)[:8]
    if not words:
        raise ValueError("Enter scientific search terms.")
    result = decode(
        fetch(
            CANADA, {"q": " ".join(words) + " AND res_format:WMS", "rows": 6}, cancel, 6 * 1024**2
        )
    )
    if result.get("success") is not True or not isinstance(
        result.get("result", {}).get("results"), list
    ):
        raise ValueError("Unexpected open-data catalogue response.")
    candidates, metadata, seen = [], [], set()
    for item in result["result"]["results"][:6]:
        title = clean(item.get("title"))
        publisher = clean((item.get("organization") or {}).get("title"))
        licence = clean(item.get("license_title"), 500)
        formats = []
        for entry in item.get("resources", [])[:30]:
            fmt = str(entry.get("format", "")).upper()
            formats.append(clean(fmt, 40))
            protocol = {"WMS": "WMS", "WFS": "WFS", "ESRI REST": "ArcGIS"}.get(fmt)
            if not protocol:
                continue
            try:
                url = entry.get("url", "")
                u = urlsplit(url)
                if u.fragment or u.username or u.password:
                    continue
                pairs = parse_qsl(u.query, max_num_fields=12)
                if any(
                    k.lower() not in ("service", "request", "version", "layers", "legend_format")
                    for k, _ in pairs
                ):
                    continue
                base = u._replace(query="").geturl()
                endpoint(base)
                if base in seen or not publisher or not title:
                    continue
                seen.add(base)
                candidates.append(resource(title, publisher, base, protocol, licence, country="CA"))
            except (ValueError, TypeError, AttributeError):
                continue
        metadata.append(
            dict(title=title, publisher=publisher, licence=licence, formats=sorted(set(formats)))
        )
    return candidates[:8], metadata


def relevance(text, terms):
    """Transparent lexical score, never a scientific classification."""
    from .discovery_context import lexical_score
    return lexical_score(text, terms)


def shortlist(rows, terms):
    return sorted(
        rows,
        key=lambda r: (
            r["endpoint"] not in (DOV, LITH, PGI, "https://ogcapi.pgi.gov.pl"),
            not bool(r["country"]),
            -relevance(r["title"], terms),
            r["protocol"] == "WMS",
        ),
    )[:MAX_REVIEW]


def review_sources(rows, bounds, terms, cancel, inspect=inspect_service, sample=obtain):
    """One capabilities call and at most one sample per approved service."""
    if not 1 <= len(rows) <= MAX_REVIEW:
        raise ValueError("Approve one to three services.")
    output = []
    for r in rows:
        if cancel():
            raise InterruptedError("Research cancelled.")
        record = dict(resource=r, status="inconclusive", reason="", sample=None, layer_title="")
        try:
            if explicitly_non_terrestrial(r["title"]):
                raise ValueError("Explicitly non-terrestrial scientific catalogue entry.")
            layers, rights, _ = inspect(r, cancel)
            eligible = [pair for pair in layers if re.fullmatch(r"[\w.:-]{1,200}", pair[0])]
            if r.get("layer"):
                eligible = [pair for pair in eligible if pair[0] == r["layer"]]
            if not eligible:
                raise ValueError("No supported advertised layer.")
            key, title = max(eligible, key=lambda pair: relevance(" ".join(pair), terms))
            if len(eligible) > 1 and not relevance(" ".join((key, title)), terms):
                raise ValueError("No clear lexical layer match; inspect manually.")
            record["resource"] = validate(
                dict(r, layer=key, licence=clean(r["licence"] or rights, 500))
            )
            record["layer_title"] = clean(title)
            _, meta = sample(record["resource"], bounds, True, cancel)
            record.update(
                status="sampled",
                sample=meta,
                reason="Technical sample only; scientific meaning requires review.",
            )
        except InterruptedError:
            raise
        except (ValueError, OSError, RuntimeError, TypeError, KeyError) as exc:
            record["reason"] = clean(exc, 400)
        output.append(record)
    return output


def report_lines(rows):
    lines = ["Scientific research review — bounded samples, not complete coverage"]
    for i, row in enumerate(rows, 1):
        r = row["resource"]
        lines.append(f"{i}. {r['title']} · {r['publisher']} · {row['status']}")
        if row["sample"]:
            meta = row["sample"]
            fields = ", ".join(meta.get("fields", [])[:20]) or "map portrayal"
            lines.append(f"  {row['layer_title']} · {fields}")
        lines.append("  " + row["reason"])
    return "\n".join(lines)
