"""Opt-in market evidence. Each collection makes one fixed-host HTTPS request."""

import http.client
import json
import os
import re
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

KEYS = {
    "exa": "EXA_API_KEY",
    "parallel": "PARALLEL_API_KEY",
    "apify": "APIFY_TOKEN",
    "tinyfish": "TINYFISH_API_KEY",
}
_ENDPOINTS = {
    "exa": ("api.exa.ai", "/search"),
    "parallel": ("api.parallel.ai", "/v1/search"),
    "apify": (
        "api.apify.com",
        (
            "/v2/actors/apify~website-content-crawler/run-sync-get-dataset-items"
            "?format=json&timeout=60&maxTotalChargeUsd=1&restartOnError=false"
        ),
    ),
    "tinyfish": ("api.fetch.tinyfish.ai", "/"),
}
_MAX_BYTES = 4_000_000
_DOMAIN = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{2,59})"
)
_SENSITIVE = re.compile(
    r"token|secret|password|passwd|session|auth|signature|api[_-]?key|^key$|^sig$|^code$",
    re.IGNORECASE,
)


def public_url(value: str) -> str:
    """Validate a public-looking citation or fetch target without resolving it."""
    error = "expected a public HTTPS URL without credentials"
    if (
        not isinstance(value, str)
        or len(value) > 2048
        or re.search(r'[\s\x00-\x1f\x7f\\<>"`]', value)
    ):
        raise ValueError(error)
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
    except ValueError:
        raise ValueError(error) from None
    if (
        parts.scheme != "https"
        or not parts.netloc.isascii()
        or parts.netloc.lower() not in (host, host + ":443")
        or len(host) > 253
        or not _DOMAIN.fullmatch(host)
        or host.endswith(
            (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".onion")
        )
    ):
        raise ValueError(error)
    query = []
    for name, item in parse_qsl(parts.query, keep_blank_values=True, max_num_fields=50):
        if _SENSITIVE.search(name):
            raise ValueError(error)
        if name.lower().startswith("utm_") or name.lower() in ("gclid", "fbclid"):
            continue
        query.append((name, item))
    path = quote(parts.path or "/", safe="/%:@!$&'*,;=+")
    result = urlunsplit(("https", host, path, urlencode(query), ""))
    if len(result) > 2048:
        raise ValueError(error)
    return result


def _post(provider, payload):
    env = KEYS[provider]
    key = os.getenv(env, "")
    if not key or not re.fullmatch(r"[!-~]+", key):
        raise RuntimeError(f"set {env} for {provider}")
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if provider == "apify":
        headers["Authorization"] = "Bearer " + key
    else:
        headers["X-API-Key"] = key
    host, path = _ENDPOINTS[provider]
    conn = http.client.HTTPSConnection(host, timeout=75 if provider == "apify" else 30)
    try:
        conn.request("POST", path, body=json.dumps(payload).encode(), headers=headers)
        response = conn.getresponse()
        if response.status not in (200, 201):
            raise RuntimeError(f"{provider} HTTP {response.status}")
        raw = response.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise RuntimeError(f"{provider} response too large")
        if key.encode() in raw:
            raise RuntimeError(f"{provider} response contains credentials")
        return json.loads(raw)
    except (OSError, http.client.HTTPException):
        raise RuntimeError(f"{provider} connection failed") from None
    except (ValueError, RecursionError):
        raise RuntimeError(f"{provider} invalid JSON") from None
    finally:
        conn.close()


def _payload(provider, query, targets, limit):
    if provider in ("exa", "parallel"):
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 500:
            raise ValueError("provide a search query of 1 to 500 characters")
        if provider == "exa":
            return {
                "query": query.strip(),
                "numResults": limit,
                "contents": {"highlights": True},
            }
        return {
            "search_queries": [query.strip()],
            "advanced_settings": {"max_results": limit},
        }
    if provider == "tinyfish":
        # Prefer a fresh page and leave time for the enclosing HTTPS response.
        return {"urls": targets, "ttl": 0, "per_url_timeout_ms": 20_000}
    return {
        "startUrls": [{"url": url} for url in targets],
        "crawlerType": "cheerio",
        "maxCrawlDepth": 0,
        "maxCrawlPages": len(targets),
        "maxResults": len(targets),
        "respectRobotsTxtFile": True,
        "maxSessionRotations": 0,
        "maxRequestRetries": 0,
        "useSitemaps": False,
        "useLlmsTxt": False,
        "saveMarkdown": False,
        "ignoreHttpsErrors": False,
    }


def _clean(value, size):
    if not isinstance(value, str):
        return ""
    return " ".join(value.encode("utf-8", "replace").decode().split())[:size]


def _row(provider, item):
    url, title, text = item.get("url"), item.get("title"), item.get("text")
    published = None
    if provider in ("exa", "parallel"):
        pieces = item.get("highlights" if provider == "exa" else "excerpts")
        if isinstance(pieces, list):
            excerpts = (p for p in pieces if isinstance(p, str) and p.strip())
            text = " … ".join(excerpts) or text
        published = item.get("publishedDate" if provider == "exa" else "publish_date")
    elif provider == "apify":
        metadata, crawl = item.get("metadata"), item.get("crawl")
        if isinstance(metadata, dict):
            title = metadata.get("title")
        if isinstance(crawl, dict):
            url = crawl.get("loadedUrl") or url
    else:
        url = item.get("final_url") or url
        published = item.get("published_date")
    url = public_url(url)
    row = {
        "url": url,
        "title": _clean(title, 300) or urlsplit(url).hostname,
        "text": _clean(text, 4000),
    }
    date = _clean(published, 40)
    if date:
        row["published"] = date
    return row


def collect(provider: str, query: str, urls: list[str], limit: int) -> list[dict]:
    """Search by query or read explicit URLs. Treat returned evidence as untrusted."""
    if not isinstance(provider, str) or provider not in KEYS:
        raise ValueError("unknown market provider")
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("limit must be an integer from 1 to 10")
    targets = []
    if provider in ("tinyfish", "apify"):
        if not isinstance(urls, list) or not 1 <= len(urls) <= limit:
            raise ValueError(f"{provider} requires 1 to {limit} public URLs")
        targets = list(dict.fromkeys(public_url(url) for url in urls))
    data = _post(provider, _payload(provider, query, targets, limit))
    items = data
    if provider != "apify":
        items = data.get("results") if isinstance(data, dict) else None
    if type(items) is not list:
        raise RuntimeError(f"{provider} invalid results")
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            row = _row(provider, item)
        except ValueError:
            continue
        if row["text"] and (not targets or row["url"] in targets):
            rows.append(row)
        if len(rows) == limit:
            break
    if not rows and (items or isinstance(data, dict) and data.get("errors")):
        raise RuntimeError(f"{provider} returned no usable public evidence")
    return rows
