from __future__ import annotations

import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from app import config, main
from app.db import db_session, get_batch_stats, utc_now
from app.pipeline import domains as domains_mod
from app.pipeline import firecrawl as fc_mod
from app.pipeline import icp_ai as icp_mod


def test_extract_page_text_strips_boilerplate_and_keeps_4000_chars():
    main_body = "We build automated revenue workflows for B2B SaaS sales teams. " * 90
    html = f"""
    <html>
      <head>
        <title>Acme RevOps</title>
        <meta name="description" content="Revenue automation platform." />
      </head>
      <body>
        <header><nav>Pricing Docs Login Sign Up Mega Menu Item</nav></header>
        <div id="cookie-consent-banner" class="cookie-banner">Accept all cookies GDPR notice</div>
        <main><article>{main_body}</article></main>
        <aside>Sidebar promo link</aside>
        <footer>Copyright 2026 Terms Privacy</footer>
      </body>
    </html>
    """
    title, text = domains_mod._extract_page_text(html)
    assert title == "Acme RevOps"
    assert "Mega Menu Item" not in text
    assert "Accept all cookies" not in text
    assert "Sidebar promo link" not in text
    assert "Copyright 2026" not in text
    assert "We build automated revenue workflows" in text
    assert len(text) == 4000


def test_extract_page_text_falls_back_when_stripped_text_is_too_short():
    html = """
    <html>
      <head><title>Tiny Site</title></head>
      <body>
        <div class="hero-banner">Short hero copy that lives inside a class matching banner so stripping would leave it empty.</div>
      </body>
    </html>
    """
    title, text = domains_mod._extract_page_text(html)
    assert title == "Tiny Site"
    assert "Short hero copy" in text


def test_js_shell_not_falsely_marked_parked(monkeypatch):
    monkeypatch.setattr(domains_mod, "_dns_lookup", lambda _d: (True, "Google Workspace"))
    monkeypatch.setattr(config.settings, "firecrawl_api_key", "")
    monkeypatch.setattr(config.settings, "firecrawl_base_url", config.DEFAULT_FIRECRAWL_BASE_URL)
    monkeypatch.setattr(config.settings, "firecrawl_mode", "fallback")

    spa_html = '<html><head><title>App</title></head><body><div id="root"></div><script src="/bundle.js"></script></body></html>'
    parked_html = "<html><head><title>For Sale</title></head><body><p>This domain is for sale at Sedo.</p></body></html>"

    assert domains_mod._looks_like_js_shell(spa_html, "App") is True

    def handler(request: httpx.Request) -> httpx.Response:
        if "spa.example" in str(request.url):
            return httpx.Response(200, text=spa_html, headers={"content-type": "text/html"})
        return httpx.Response(200, text=parked_html, headers={"content-type": "text/html"})

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            spa_res = await domains_mod._check_domain_live("spa.example", client)
            parked_res = await domains_mod._check_domain_live("parked.example", client)
            return spa_res, parked_res

    spa_res, parked_res = asyncio.run(_run())
    assert spa_res["is_alive"] is True
    assert spa_res["is_parked"] is False
    assert spa_res["scrape_source"] == "http"
    assert parked_res["is_alive"] is False
    assert parked_res["is_parked"] is True


def test_firecrawl_fallback_matrix(monkeypatch):
    monkeypatch.setattr(config.settings, "firecrawl_api_key", "fc-test-key")
    monkeypatch.setattr(config.settings, "firecrawl_base_url", config.DEFAULT_FIRECRAWL_BASE_URL)
    monkeypatch.setattr(config.settings, "firecrawl_mode", "fallback")

    def fake_dns(domain: str) -> tuple[bool, str]:
        if domain == "dead.example":
            return False, ""
        return True, "Google Workspace"

    monkeypatch.setattr(domains_mod, "_dns_lookup", fake_dns)

    long_static_body = "B2B logistics software helping mid-market distributors cut freight costs by 18%. " * 8
    static_html = f"<html><head><title>Static Co</title></head><body><main>{long_static_body}</main></body></html>"
    spa_html = '<html><head><title>SPA</title></head><body><div id="root"></div><script src="/a.js"></script></body></html>'

    fc_calls: list[dict] = []

    def http_handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "static.example":
            return httpx.Response(200, text=static_html)
        if host == "waf.example":
            return httpx.Response(403, text="Just a moment...", headers={"server": "cloudflare", "cf-ray": "123"})
        if host == "spa.example":
            return httpx.Response(200, text=spa_html)
        if host == "exhausted.example":
            return httpx.Response(403, text="Blocked", headers={"server": "cloudflare"})
        if host == "after-exhausted.example":
            return httpx.Response(403, text="Blocked", headers={"server": "cloudflare"})
        return httpx.Response(404, text="Not found")

    def fc_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        fc_calls.append({"url": str(request.url), "auth": request.headers.get("authorization"), "payload": payload})
        target = payload["url"]
        if "exhausted.example" in target:
            return httpx.Response(402, json={"success": False, "error": "Insufficient credits"})
        if "waf.example" in target:
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "creditsUsed": 1,
                    "data": {
                        "markdown": "Enterprise payroll automation for fast-growing US teams. Book a demo today.",
                        "rawHtml": '<html><script src="https://js.hs-scripts.com/123.js"></script><a href="https://boards.greenhouse.io/wafco">Careers</a></html>',
                        "metadata": {"title": "WafCo Payroll", "description": "Payroll platform", "sourceURL": target, "statusCode": 200},
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "success": True,
                "creditsUsed": 1,
                "data": {
                    "markdown": "Modern AI analytics workspace built for SaaS finance leaders and CFOs.",
                    "rawHtml": "<html><body><p>AI analytics workspace</p></body></html>",
                    "metadata": {"title": "SpaCo", "sourceURL": target, "statusCode": 200},
                },
            },
        )

    async def _run():
        state = {"exhausted": False, "attempted": 0, "rescued": 0, "credits": 0}
        async with httpx.AsyncClient(transport=httpx.MockTransport(http_handler)) as http_client:
            async with httpx.AsyncClient(transport=httpx.MockTransport(fc_handler)) as fc_client:
                dead = await domains_mod._check_domain_live("dead.example", http_client, fc_client, None, state)
                static = await domains_mod._check_domain_live("static.example", http_client, fc_client, None, state)
                waf = await domains_mod._check_domain_live("waf.example", http_client, fc_client, None, state)
                spa = await domains_mod._check_domain_live("spa.example", http_client, fc_client, None, state)
                exh = await domains_mod._check_domain_live("exhausted.example", http_client, fc_client, None, state)
                after = await domains_mod._check_domain_live("after-exhausted.example", http_client, fc_client, None, state)
        return dead, static, waf, spa, exh, after, state

    dead, static, waf, spa, exh, after, state = asyncio.run(_run())

    # Dead DNS & healthy static never hit Firecrawl
    assert dead["is_alive"] is False
    assert static["is_alive"] is True
    assert static["scrape_source"] == "http"

    # WAF & SPA rescued by Firecrawl with markdown + rawHtml
    assert waf["is_alive"] is True
    assert waf["is_waf_protected"] is False
    assert waf["scrape_source"] == "firecrawl"
    assert "HubSpot" in waf["tech_stack_json"]
    assert waf["has_open_jobs"] is True
    assert "Greenhouse" in waf["jobs_snippet"]

    assert spa["is_alive"] is True
    assert spa["scrape_source"] == "firecrawl"
    assert "AI analytics workspace" in spa["homepage_text"]

    # Exactly 3 Firecrawl calls: waf, spa, exhausted (after-exhausted skipped due to 402)
    assert len(fc_calls) == 3
    for call in fc_calls:
        assert call["auth"] == "Bearer fc-test-key"
        assert call["payload"]["formats"] == ["markdown", "rawHtml"]
        assert call["payload"]["onlyMainContent"] is True

    assert state["exhausted"] is True
    assert state["rescued"] == 2
    assert state["credits"] == 2
    assert exh["is_alive"] is True and exh["is_waf_protected"] is True and exh["scrape_source"] == "http"
    assert after["is_alive"] is True and after["is_waf_protected"] is True and after["scrape_source"] == "http"


def test_self_hosted_firecrawl_omits_auth_header(monkeypatch):
    monkeypatch.setattr(config.settings, "firecrawl_api_key", "")
    monkeypatch.setattr(config.settings, "firecrawl_base_url", "http://firecrawl:3002/v1")
    monkeypatch.setattr(config.settings, "firecrawl_mode", "fallback")

    assert config.settings.firecrawl_is_self_hosted is True
    assert config.settings.firecrawl_configured is True
    assert config.settings.firecrawl_enabled is True
    assert fc_mod.is_firecrawl_enabled() is True

    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {"markdown": "Self hosted rendered content.", "rawHtml": "<p>ok</p>"},
            },
        )

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await fc_mod.scrape_url_firecrawl(client, "https://acme.example")

    res = asyncio.run(_run())
    assert res["ok"] is True
    assert captured["url"] == "http://firecrawl:3002/v1/scrape"
    assert captured["auth"] is None


def test_icp_ai_reads_full_cache_text_and_disables_reasoning_with_400_retry(monkeypatch):
    monkeypatch.setattr(config.settings, "openrouter_api_key", "sk-or-test")
    monkeypatch.setattr(config.settings, "openrouter_model", "deepseek/deepseek-v4.1-flash")
    monkeypatch.setattr(config.settings, "openrouter_disable_reasoning", True)

    full_text = ("A" * 950) + " UNIQUE_TAIL_MARKER_FOR_FULL_CACHE " + ("B" * 1000)
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO domains_cache (domain, is_alive, homepage_text, scrape_source, checked_at)
            VALUES (%s, TRUE, %s, 'firecrawl', %s)
            """,
            ("fulltext.example", full_text, utc_now()),
        )

    requests_seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        requests_seen.append(body)
        if len(requests_seen) == 1:
            return httpx.Response(400, text='{"error": "Unsupported parameter: reasoning"}')
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "is_icp": True,
                                    "confidence": 91,
                                    "reason": "Strong B2B SaaS fit.",
                                    "business_summary": "Sells SaaS automation.",
                                    "website_hook": "Offers self-serve trial.",
                                }
                            )
                        }
                    }
                ]
            },
        )

    comp = {
        "domain": "fulltext.example",
        "clean_company_name": "FullText Inc",
        "industry": "SaaS",
        "employees": "50",
        "page_title": "FullText",
        "homepage_excerpt": "A" * 900,
    }

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await icp_mod._classify_via_openrouter(client, comp, "B2B SaaS", "bakery", "en")

    res = asyncio.run(_run())
    assert res["is_icp"] is True
    assert res["confidence"] == 91
    assert len(requests_seen) == 2
    assert requests_seen[0]["reasoning"] == {"enabled": False}
    assert "reasoning" not in requests_seen[1]
    assert "UNIQUE_TAIL_MARKER_FOR_FULL_CACHE" in requests_seen[0]["messages"][1]["content"]


def test_health_and_batch_stats_expose_firecrawl_and_reasoning(monkeypatch):
    monkeypatch.setattr(config.settings, "firecrawl_api_key", "fc-live")
    monkeypatch.setattr(config.settings, "firecrawl_base_url", config.DEFAULT_FIRECRAWL_BASE_URL)
    monkeypatch.setattr(config.settings, "firecrawl_mode", "fallback")
    monkeypatch.setattr(config.settings, "openrouter_disable_reasoning", True)

    with TestClient(main.app) as client:
        h = client.get("/api/health").json()
        assert h["integrations"]["openrouter"]["disable_reasoning"] is True
        assert h["integrations"]["firecrawl"]["enabled"] is True
        assert h["integrations"]["firecrawl"]["mode"] == "fallback"
        assert h["integrations"]["firecrawl"]["self_hosted"] is False

        b = client.post("/api/batches", json={"name": "FC Stats Test"}).json()
        with db_session() as conn:
            conn.execute(
                """
                INSERT INTO batch_companies (batch_id, domain, domain_status, scrape_source)
                VALUES (%s, 'rescued.example', 'alive', 'firecrawl'),
                       (%s, 'normal.example', 'alive', 'http')
                """,
                (b["id"], b["id"]),
            )
            stats = get_batch_stats(conn, int(b["id"]))
        assert stats["domains_firecrawl_rescued"] == 1

        comps = client.get(f"/api/batches/{b['id']}/companies").json()
        by_domain = {c["domain"]: c for c in comps}
        assert by_domain["rescued.example"]["scrape_source"] == "firecrawl"
        assert by_domain["normal.example"]["scrape_source"] == "http"
