from __future__ import annotations

from typing import Any

import httpx

from app.config import settings


def is_firecrawl_enabled() -> bool:
    return bool(settings.firecrawl_enabled)


def build_scrape_endpoint(base_url: str | None = None) -> str:
    raw = (base_url if base_url is not None else settings.firecrawl_base_url).strip().rstrip("/")
    if not raw:
        raw = "https://api.firecrawl.dev/v2"
    if raw.endswith("/scrape"):
        return raw
    return f"{raw}/scrape"


def _empty_result(
    error: str,
    status_code: int = 0,
    credits_exhausted: bool = False,
    rate_limited: bool = False,
) -> dict[str, Any]:
    return {
        "ok": False,
        "status_code": status_code,
        "credits_exhausted": credits_exhausted,
        "rate_limited": rate_limited,
        "error": error,
        "markdown": "",
        "raw_html": "",
        "title": "",
        "description": "",
        "final_url": "",
        "page_status_code": 0,
        "credits_used": 0,
    }


async def scrape_url_firecrawl(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    """
    Scrape a single URL using Firecrawl Cloud or a self-hosted Firecrawl instance.
    Never raises on HTTP/network errors; returns a normalized result dictionary.
    """
    endpoint = build_scrape_endpoint()
    timeout_ms = max(5000, int(float(settings.firecrawl_timeout_seconds) * 1000))
    payload = {
        "url": url,
        "formats": ["markdown", "rawHtml"],
        "onlyMainContent": True,
        "timeout": timeout_ms,
    }
    headers: dict[str, str] = {"Content-Type": "application/json"}
    api_key = settings.firecrawl_api_key.strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    try:
        resp = await client.post(endpoint, json=payload, headers=headers)
    except (httpx.TimeoutException, httpx.HTTPError) as exc:
        return _empty_result(f"Firecrawl network error: {type(exc).__name__}")

    status = int(resp.status_code)
    if status == 402:
        return _empty_result(
            "Firecrawl credits exhausted (HTTP 402)",
            status_code=402,
            credits_exhausted=True,
        )
    if status == 429:
        return _empty_result(
            "Firecrawl rate limited (HTTP 429)",
            status_code=429,
            rate_limited=True,
        )
    if status >= 400:
        return _empty_result(
            f"Firecrawl HTTP {status}: {(resp.text or '')[:160]}",
            status_code=status,
        )

    try:
        body = resp.json()
    except ValueError:
        return _empty_result("Firecrawl returned invalid JSON", status_code=status)

    if not isinstance(body, dict):
        return _empty_result("Firecrawl returned unexpected JSON payload", status_code=status)
    if body.get("success") is False:
        return _empty_result(str(body.get("error") or "Firecrawl scrape failed"), status_code=status)

    data = body.get("data")
    if not isinstance(data, dict):
        return _empty_result("Firecrawl response missing data object", status_code=status)

    markdown = str(data.get("markdown") or "").strip()
    raw_html = str(data.get("rawHtml") or data.get("html") or "").strip()
    if not markdown and not raw_html:
        return _empty_result("Empty Firecrawl response", status_code=status)

    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    title = str(meta.get("title") or "").strip()[:200]
    description = str(meta.get("description") or "").strip()
    final_url = str(meta.get("sourceURL") or meta.get("url") or url).strip()
    try:
        page_status_code = int(meta.get("statusCode") or 200)
    except (TypeError, ValueError):
        page_status_code = 200

    raw_credits = body.get("creditsUsed", data.get("creditsUsed", 1))
    try:
        credits_used = int(raw_credits) if raw_credits is not None else 1
    except (TypeError, ValueError):
        credits_used = 1

    return {
        "ok": True,
        "status_code": status,
        "credits_exhausted": False,
        "rate_limited": False,
        "error": "",
        "markdown": markdown,
        "raw_html": raw_html,
        "title": title,
        "description": description,
        "final_url": final_url,
        "page_status_code": page_status_code,
        "credits_used": max(0, credits_used),
    }
