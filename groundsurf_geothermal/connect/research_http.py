"""Read-only scientific HTTPS transport. TLS identity and public address pinning."""

from contextlib import contextmanager
from contextvars import ContextVar
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
from urllib.parse import urlencode, urlsplit


def endpoint(value):
    if (
        not isinstance(value, str)
        or len(value) > 1200
        or not value.isascii()
        or re.search(r"[\x00-\x20\\%#?]", value)
    ):
        raise ValueError(
            "Use a public HTTPS service base address without credentials or parameters."
        )
    u = urlsplit(value)
    if (
        u.scheme != "https"
        or not u.hostname
        or u.netloc != u.hostname
        or "." not in u.hostname
        or not re.fullmatch(r"[a-z0-9.-]+", u.hostname)
    ):
        raise ValueError("Unsupported scientific service address.")
    if not re.search(r"[a-z]", u.hostname.rsplit(".", 1)[-1]):
        raise ValueError("A public DNS hostname is required.")
    if u.hostname.endswith((".localhost", ".local", ".internal", ".home.arpa")) or any(
        x in (".", "..") for x in u.path.split("/")
    ):
        raise ValueError("Private or relative endpoint.")
    return u


_budget = ContextVar("scientific_request_budget", default=None)


@contextmanager
def research_budget():
    used = {"requests": 0, "bytes": 0}
    token = _budget.set(used)
    try:
        yield used
    finally:
        _budget.reset(token)


def fetch(url, params, cancel=lambda: False, limit=2 * 1024**2):
    u = endpoint(url)
    if cancel():
        raise InterruptedError("Research cancelled.")
    used = _budget.get()
    if used is not None:
        if used["requests"] >= 16 or used["bytes"] >= 12 * 1024**2:
            raise InterruptedError("Scientific request budget exhausted.")
        used["requests"] += 1
        limit = min(limit, 12 * 1024**2 - used["bytes"])
    addresses = socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not public(row[4][0]) for row in addresses):
        raise ValueError("The endpoint does not resolve exclusively to public addresses.")
    deadline = time.monotonic() + 20
    context = ssl.create_default_context()
    connection = http.client.HTTPSConnection(u.hostname, timeout=7, context=context)
    # Connect directly to the inspected address. HTTPS still verifies the original host.
    family, kind, proto, _, address = addresses[0]
    sock = socket.socket(family, kind, proto)
    try:
        sock.settimeout(7)
        sock.connect(address)
        connection.sock = context.wrap_socket(sock, server_hostname=u.hostname)
        path = u.path or "/"
        connection.request(
            "GET",
            path + ("?" + urlencode(params) if params else ""),
            headers={"User-Agent": "GroundSurf-Connector/0.10.1", "Accept-Encoding": "identity"},
        )
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"Public service returned HTTP {response.status}.")
        if response.getheader("Content-Encoding", "identity").lower() != "identity":
            raise ValueError("Encoded response is unsupported.")
        if int(response.getheader("Content-Length", "0")) > limit:
            raise ValueError("Response exceeds the inspection limit.")
        data = bytearray()
        while len(data) <= limit:
            if cancel() or time.monotonic() > deadline:
                raise InterruptedError("Research cancelled or timed out.")
            chunk = response.read1(min(65536, limit + 1 - len(data)))
            if not chunk:
                return bytes(data)
            if used is not None:
                used["bytes"] += len(chunk)
            data.extend(chunk)
        raise ValueError("Response exceeds the inspection limit.")
    finally:
        connection.close()
        sock.close()


def public(address):
    ip = ipaddress.ip_address(address)
    if ip.version == 6 and (
        ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip in ipaddress.ip_network("64:ff9b::/96")
    ):
        return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def decode(raw):
    def finite(value):
        raise ValueError("Non-finite JSON number.")

    return json.loads(raw.decode("utf-8"), parse_constant=finite)
