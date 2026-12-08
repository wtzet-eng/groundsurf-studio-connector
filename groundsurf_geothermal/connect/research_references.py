"""Read only public DataCite metadata. DOI records are leads with unverified coverage."""

import re
from .research_http import decode, fetch, endpoint
from .resource_research import clean

BASE = "https://api.datacite.org/dois"
DOI = re.compile(r"10\.[0-9]{4,9}/[A-Za-z0-9._/-]{1,150}")


def safe_doi(value):
    return (
        isinstance(value, str)
        and DOI.fullmatch(value)
        and all(part not in ("", ".", "..") for part in value.split("/"))
    )


def records(phrase, cancel, related=None):
    if related is None:
        params = {"query": phrase, "resource-type-id": "dataset", "page[size]": 3}
        data = decode(fetch(BASE, params, cancel, 512 * 1024))["data"]
    else:
        if not safe_doi(related):
            raise ValueError("Unexpected scientific reference.")
        data = [decode(fetch(BASE + "/" + related, {}, cancel, 512 * 1024))["data"]]
    if not isinstance(data, list):
        raise ValueError("Unexpected DOI catalogue response.")
    leads = []
    for item in data[:3]:
        attrs = item["attributes"]
        if not safe_doi(item.get("id")) or not attrs.get("titles"):
            continue
        links = [
            r["relatedIdentifier"]
            for r in (attrs.get("relatedIdentifiers") or [])[:15]
            if isinstance(r, dict)
            and r.get("relatedIdentifierType") == "DOI"
            and safe_doi(r.get("relatedIdentifier"))
        ]
        try:
            landing = endpoint(attrs.get("url")).geturl()
        except ValueError:
            landing = ""
        leads.append(
            dict(
                doi=item["id"],
                landing=landing,
                title=clean(attrs["titles"][0]["title"], 120),
                publisher=clean(attrs.get("publisher"), 100),
                related=links[:3],
                relations=[clean(r.get("relationType"), 40) + " · " + r["relatedIdentifier"]
                           for r in (attrs.get("relatedIdentifiers") or [])[:15] if isinstance(r, dict)
                           and r.get("relatedIdentifierType") == "DOI" and safe_doi(r.get("relatedIdentifier"))][:3],
                version=clean(attrs.get("version"), 80),
                licence=", ".join(clean(r.get("rights"), 120) for r in
                                  (attrs.get("rightsList") or [])[:3] if isinstance(r, dict)),
            )
        )
    return leads


def inspect_landing(lead, cancel):
    """Inspect public HTML links on a registered landing page, respecting robots.txt."""
    from html.parser import HTMLParser
    from urllib.parse import parse_qsl, urljoin, urlsplit
    from urllib.robotparser import RobotFileParser
    from .resource_research import resource

    page = lead["landing"]
    host = endpoint(page).hostname
    robots = RobotFileParser()
    policy = fetch(f"https://{host}/robots.txt", {}, cancel, 128 * 1024)
    robots.parse(policy.decode("utf-8", "replace").splitlines())
    if (
        not robots.can_fetch("GroundSurf-Connector", page)
        or robots.crawl_delay("GroundSurf-Connector")
        or robots.request_rate("GroundSurf-Connector")
    ):
        raise ValueError("Site access policy requires a separate review.")
    html = fetch(page, {}, cancel, 512 * 1024)
    if b"<html" not in html[:8192].lower():
        raise ValueError("No supported HTML landing page.")
    candidates = []

    class Links(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag != "a" or len(candidates) >= 3:
                return
            href = dict(attrs).get("href")
            if not isinstance(href, str) or len(href) > 1200:
                return
            try:
                link = urlsplit(urljoin(page, href))
                base = link._replace(query="", fragment="").geturl()
                endpoint(base)
                query = {k.lower(): v.lower() for k, v in parse_qsl(link.query, max_num_fields=4)}
                if set(query) - {"request", "service", "version"}:
                    return
                protocol = query.get("service", link.path.rstrip("/").split("/")[-1]).upper()
                if protocol not in ("WFS", "WMS"):
                    if not re.search(
                        r"/rest/services/.+/(?:FeatureServer|MapServer)(?:/[0-9]+)?$",
                        link.path,
                        re.I,
                    ):
                        return
                    protocol = "ArcGIS"
                if all(r["endpoint"] != base for r in candidates):
                    candidates.append(
                        resource(
                            lead["title"],
                            "Service publisher unconfirmed; linked by " + lead["publisher"],
                            base,
                            protocol,
                        )
                    )
            except ValueError:
                return

    Links().feed(html.decode("utf-8", "replace"))
    return candidates


def institutions(phrase, cancel):
    """Research Organization Registry names and official websites, without coverage claims."""
    data = decode(
        fetch("https://api.ror.org/v2/organizations", {"query": phrase}, cancel, 512 * 1024)
    )
    if not isinstance(data.get("items"), list):
        raise ValueError("Unexpected organisation catalogue response.")
    results = []
    for obj in data["items"][:3]:
        name = next(
            (clean(n["value"], 100) for n in obj["names"] if "ror_display" in n["types"]), ""
        )
        website = next((v["value"] for v in obj["links"] if v.get("type") == "website"), "")
        try:
            landing = endpoint(website).geturl()
        except ValueError:
            continue
        if name and obj.get("status") == "active":
            results.append(
                dict(title=name, publisher=name, landing=landing, related=[], institution=True)
            )
    return results
