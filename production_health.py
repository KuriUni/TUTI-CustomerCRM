"""Read-only health probe for the production license nodes.

The CRM is an operations console, so it is useful to see whether the public
license nodes answer before blaming the admin API. Two hard rules keep this
from becoming a request forgery gadget:

* the node list comes from the operator's environment (``CRM_PRODUCTION_NODES``)
  or the built-in defaults, never from the request;
* only the fixed path ``/ha/health.php`` is fetched, with redirects disabled.

The endpoint returns status only — never headers, bodies or credentials.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import crm_time

PROBE_PATH = "/ha/health.php"
TIMEOUT_SECONDS = 6.0
CACHE_SECONDS = 30.0
MAX_NODES = 6
DEFAULT_NODES = ("https://2415.jp/license", "https://backup.2415.jp/license")
USER_AGENT = "TUTI-CRM-Health/1.0"

_CACHE_LOCK = threading.Lock()
_CACHE: dict = {"stamp": 0.0, "payload": None}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects are a way to escape the allowlist, so none are followed."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - urllib hook
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _clean_base(value: str) -> str:
    raw = (value or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("invalid node url")
    if parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ValueError("invalid node url")
    if parsed.scheme == "http" and parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("node urls must use https")
    return raw


def nodes() -> list:
    """Return the allowlisted node base URLs, in display order."""
    raw = os.environ.get("CRM_PRODUCTION_NODES")
    candidates = [item for item in (raw or "").split(",")] if raw else list(DEFAULT_NODES)
    cleaned, seen = [], set()
    for candidate in candidates:
        try:
            base = _clean_base(candidate)
        except ValueError:
            continue
        if base in seen:
            continue
        seen.add(base)
        cleaned.append(base)
        if len(cleaned) >= MAX_NODES:
            break
    return cleaned


def _label(base: str) -> str:
    parsed = urllib.parse.urlparse(base)
    host = parsed.hostname or base
    host = host.replace("www.", "")
    return host


def _probe(base: str) -> dict:
    url = base + PROBE_PATH
    if urllib.parse.urlparse(url).netloc != urllib.parse.urlparse(base).netloc:
        raise ValueError("invalid node url")
    started = time.monotonic()
    status, ok, detail = 0, False, ""
    try:
        request = urllib.request.Request(url, method="GET", headers={
            "Accept": "application/json", "User-Agent": USER_AGENT, "Cache-Control": "no-store"})
        with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
            status = int(response.status)
            body = response.read(4096)
        ok = status == 200 and b'"ok":true' in body.replace(b' ', b'')
        if not ok and status == 200:
            detail = "probe reported unhealthy"
    except urllib.error.HTTPError as error:
        status = int(error.code)
        detail = "probe failed" if status >= 500 else "not available"
        try:
            error.close()
        except Exception:
            pass
    except (urllib.error.URLError, TimeoutError, OSError):
        detail = "no response"
    latency = int(round((time.monotonic() - started) * 1000))
    return {
        "name": _label(base),
        "url": base + PROBE_PATH,
        "ok": ok,
        "status": status,
        "latency_ms": latency,
        "detail": detail,
    }


def snapshot(force: bool = False) -> dict:
    """Probe every node, reusing a short-lived cache unless ``force`` is set."""
    now = time.time()
    with _CACHE_LOCK:
        cached = _CACHE["payload"]
        if cached is not None and not force and now - _CACHE["stamp"] < CACHE_SECONDS:
            return {**cached, "cached": True}
    results = [_probe(base) for base in nodes()]
    payload = {
        "nodes": results,
        "checked_at": crm_time.now_utc(),
        "all_ok": bool(results) and all(item["ok"] for item in results),
        "cached": False,
    }
    with _CACHE_LOCK:
        _CACHE["stamp"] = time.time()
        _CACHE["payload"] = payload
    return payload


def reset_cache() -> None:
    with _CACHE_LOCK:
        _CACHE["stamp"] = 0.0
        _CACHE["payload"] = None


def encode(payload: dict) -> dict:
    """Shape the payload for the API response (no raw bodies, no headers)."""
    return json.loads(json.dumps(payload, ensure_ascii=False, default=str))
