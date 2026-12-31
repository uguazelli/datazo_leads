from __future__ import annotations

import asyncio
import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin

import dns.resolver
import httpx
import psycopg
from bs4 import BeautifulSoup

from app.config import settings
from app.db import db_session, get_effective_dry_run, jsonb, utc_now
from app.job_runner import JobContext

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

_PARKED_SIGNATURES = (
    "domain is for sale",
    "buy this domain",
    "this domain may be for sale",
    "sedoparking",
    "hugedomains",
    "afternic",
    "dan.com",
    "godaddy.com/domain",
    "parked free",
    "domain parked",
    "compre este domínio",
    "domínio à venda",
    "is parked",
)

_TECH_SIGNATURES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("HubSpot", re.compile(r"hs-scripts\.com|hubspot\.com|hsforms\.net|_hsq", re.I)),
    ("Salesforce", re.compile(r"force\.com|salesforce\.com|pardot\.com", re.I)),
    ("Marketo", re.compile(r"marketo\.net|munchkin\.marketo", re.I)),
    ("Klaviyo", re.compile(r"static\.klaviyo\.com|klaviyo\.com", re.I)),
    ("Intercom", re.compile(r"widget\.intercom\.io|intercomcdn\.com", re.I)),
    ("Drift", re.compile(r"js\.driftt\.com|drift\.com", re.I)),
    ("Zendesk", re.compile(r"static\.zdassets\.com|zendesk\.com", re.I)),
    ("Freshdesk", re.compile(r"freshchat|freshdesk\.com", re.I)),
    ("Shopify", re.compile(r"cdn\.shopify\.com|myshopify\.com", re.I)),
    ("WooCommerce", re.compile(r"woocommerce|wc-ajax", re.I)),
    ("Webflow", re.compile(r"website-files\.com|data-wf-site|webflow", re.I)),
    ("WordPress", re.compile(r"wp-content/|wp-includes/", re.I)),
    ("Next.js", re.compile(r"__NEXT_DATA__|/_next/static/", re.I)),
    ("Stripe", re.compile(r"js\.stripe\.com|stripe\.com/v3", re.I)),
    ("Segment", re.compile(r"cdn\.segment\.com|analytics\.js", re.I)),
    ("Mixpanel", re.compile(r"cdn\.mxpnl\.com|mixpanel", re.I)),
    ("PostHog", re.compile(r"posthog\.com|app\.posthog", re.I)),
    ("Amplitude", re.compile(r"cdn\.amplitude\.com", re.I)),
    ("Google Tag Manager", re.compile(r"googletagmanager\.com/gtm\.js", re.I)),
    ("Google Analytics", re.compile(r"google-analytics\.com|gtag\(", re.I)),
    ("Google Ads", re.compile(r"googleadservices\.com|AW-\d+|googleads\.g\.doubleclick\.net", re.I)),
    ("Meta Pixel", re.compile(r"connect\.facebook\.net|fbq\(", re.I)),
    ("LinkedIn Insight", re.compile(r"snap\.licdn\.com|_linkedin_partner_id", re.I)),
    ("TikTok Pixel", re.compile(r"analytics\.tiktok\.com|ttq\.load", re.I)),
    ("Microsoft Ads", re.compile(r"bat\.bing\.com", re.I)),
    ("Reddit Pixel", re.compile(r"alb\.reddit\.com|rdt\(", re.I)),
    ("Hotjar", re.compile(r"static\.hotjar\.com", re.I)),
    ("Clarity", re.compile(r"clarity\.ms/tag", re.I)),
    ("Calendly", re.compile(r"assets\.calendly\.com|calendly\.com/", re.I)),
    ("Chili Piper", re.compile(r"chilipiper\.com", re.I)),
    ("Crisp", re.compile(r"client\.crisp\.chat", re.I)),
    ("RD Station", re.compile(r"d335luupugsy2\.cloudfront\.net|rdstation", re.I)),
    ("ActiveCampaign", re.compile(r"diffuser-cdn\.app-us1\.com|activecampaign", re.I)),
    ("Mailchimp", re.compile(r"chimpstatic\.com|list-manage\.com", re.I)),
    ("Cloudflare", re.compile(r"challenges\.cloudflare\.com|__cf_bm", re.I)),
)

_ATS_SIGNATURES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Greenhouse", re.compile(r"(?:boards|job-boards)\.greenhouse\.io|greenhouse\.io/", re.I)),
    ("Lever", re.compile(r"jobs\.lever\.co|lever\.co/", re.I)),
    ("Ashby", re.compile(r"jobs\.ashbyhq\.com|ashbyhq\.com/", re.I)),
    ("Workable", re.compile(r"apply\.workable\.com|workable\.com/", re.I)),
    ("BambooHR", re.compile(r"bamboohr\.com/(?:careers|jobs)", re.I)),
    ("SmartRecruiters", re.compile(r"jobs\.smartrecruiters\.com", re.I)),
    ("Recruitee", re.compile(r"\.recruitee\.com", re.I)),
    ("Rippling", re.compile(r"ats\.rippling\.com", re.I)),
    ("Personio", re.compile(r"\.jobs\.personio\.(?:de|com)", re.I)),
    ("Gupy", re.compile(r"\.gupy\.io", re.I)),
    ("Breezy HR", re.compile(r"\.breezy\.hr", re.I)),
)

_CAREERS_HREF_RE = re.compile(r"(?:/careers|/jobs|/join-us|/work-with-us|/vagas|/trabalhe-conosco|carreiras)\b", re.I)


def _is_cache_fresh(checked_at: Any, ttl_days: int) -> bool:
    if not checked_at:
        return False
    try:
        dt = checked_at if isinstance(checked_at, datetime) else datetime.fromisoformat(str(checked_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - dt < timedelta(days=ttl_days)
    except ValueError:
        return False


def _dns_lookup(domain: str) -> tuple[bool, str]:
    resolver = dns.resolver.Resolver()
    resolver.timeout = 4.0
    resolver.lifetime = 4.0

    has_address = False
    for rtype in ("A", "AAAA"):
        try:
            ans = resolver.resolve(domain, rtype)
            if ans:
                has_address = True
                break
        except Exception:
            continue

    mx_provider = ""
    try:
        mx_ans = resolver.resolve(domain, "MX")
        mx_hosts = " ".join(str(r.exchange).lower() for r in mx_ans)
        if "google.com" in mx_hosts or "googlemail.com" in mx_hosts:
            mx_provider = "Google Workspace"
        elif "outlook.com" in mx_hosts or "protection.outlook" in mx_hosts:
            mx_provider = "Microsoft 365"
        elif "zoho" in mx_hosts:
            mx_provider = "Zoho Mail"
        elif "mimecast" in mx_hosts:
            mx_provider = "Mimecast"
        elif "pphosted" in mx_hosts:
            mx_provider = "Proofpoint"
        elif mx_hosts.strip():
            mx_provider = "Custom MX"
    except Exception:
        pass

    return has_address, mx_provider


def _detect_tech_and_careers(html: str, base_url: str, mx_provider: str) -> tuple[list[str], str, bool, str]:
    techs: list[str] = []
    for name, pattern in _TECH_SIGNATURES:
        if pattern.search(html):
            techs.append(name)
    if mx_provider in ("Google Workspace", "Microsoft 365") and mx_provider not in techs:
        techs.append(mx_provider)

    careers_url = ""
    has_open_jobs = False
    jobs_snippet = ""

    for ats_name, pattern in _ATS_SIGNATURES:
        if pattern.search(html):
            has_open_jobs = True
            jobs_snippet = f"Hiring via {ats_name}"
            break

    try:
        soup = BeautifulSoup(html, "lxml")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            abs_url = urljoin(base_url, href)
            if any(pat.search(abs_url) for _, pat in _ATS_SIGNATURES):
                careers_url = abs_url
                has_open_jobs = True
                if not jobs_snippet:
                    for ats_name, pat in _ATS_SIGNATURES:
                        if pat.search(abs_url):
                            jobs_snippet = f"Hiring via {ats_name}"
                            break
                break
            if not careers_url and _CAREERS_HREF_RE.search(href):
                careers_url = abs_url
                text_hint = a.get_text(" ", strip=True)[:60]
                if not jobs_snippet:
                    jobs_snippet = f"Careers page ({text_hint})" if text_hint else "Active careers page"
    except Exception:
        pass

    return techs[:14], careers_url, has_open_jobs, jobs_snippet


def _extract_page_text(html: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(" ", strip=True)[:200] if soup.title else ""

    meta_desc = ""
    meta_tag = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    if meta_tag and meta_tag.get("content"):
        meta_desc = str(meta_tag["content"]).strip()

    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()

    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()
    parts = [p for p in (title, meta_desc, text) if p]
    combined = " — ".join(parts)
    return title, combined[:3500]


def _simulate_domain(domain: str, company_name: str, industry: str) -> dict[str, Any]:
    low = domain.lower()
    h = int(hashlib.md5(low.encode("utf-8")).hexdigest()[:8], 16)

    if any(k in low for k in ("dead", "offline", "inactive", "expired", "404")):
        return {
            "final_url": "",
            "http_status": 0,
            "is_alive": False,
            "is_parked": False,
            "is_waf_protected": False,
            "fail_reason": "DNS failed / site offline (simulated)",
            "page_title": "",
            "homepage_text": "",
            "tech_stack_json": [],
            "mx_provider": "",
            "careers_url": "",
            "has_open_jobs": False,
            "jobs_snippet": "",
        }
    if any(k in low for k in ("parked", "forsale", "domainstore")):
        return {
            "final_url": f"https://{domain}",
            "http_status": 200,
            "is_alive": False,
            "is_parked": True,
            "is_waf_protected": False,
            "fail_reason": "Parked / for-sale domain (simulated)",
            "page_title": "Domain is for sale",
            "homepage_text": "This domain is parked and available for purchase.",
            "tech_stack_json": [],
            "mx_provider": "",
            "careers_url": "",
            "has_open_jobs": False,
            "jobs_snippet": "",
        }

    tech_pool = [
        ["HubSpot", "Google Tag Manager", "Google Workspace"],
        ["Salesforce", "Meta Pixel", "Google Ads", "Microsoft 365"],
        ["Klaviyo", "Shopify", "Meta Pixel", "Google Analytics"],
        ["Intercom", "Stripe", "Webflow", "Google Workspace"],
        ["RD Station", "WordPress", "Google Ads", "TikTok Pixel", "Google Workspace"],
        ["HubSpot", "LinkedIn Insight", "Google Ads", "Next.js", "Microsoft 365"],
    ]
    techs = tech_pool[h % len(tech_pool)]
    mx_provider = "Google Workspace" if "Google Workspace" in techs else "Microsoft 365"

    slug = domain.split(".")[0]
    ats_choices = [
        ("Greenhouse", f"https://boards.greenhouse.io/{slug}"),
        ("Ashby", f"https://jobs.ashbyhq.com/{slug}"),
        ("Lever", f"https://jobs.lever.co/{slug}"),
        ("Gupy", f"https://{slug}.gupy.io"),
    ]
    has_jobs = (h % 3 == 0)
    if has_jobs:
        ats_name, careers_url = ats_choices[h % len(ats_choices)]
        jobs_snippet = f"Hiring via {ats_name}"
    else:
        careers_url = f"https://{domain}/careers" if (h % 2 == 0) else ""
        jobs_snippet = "Active careers page" if careers_url else ""

    ind_label = industry or "B2B Services"
    name_label = company_name or domain
    homepage_text = (
        f"{name_label} — {ind_label}. "
        f"We help mid-market teams improve operations, efficiency, and predictable revenue growth "
        f"using {', '.join(techs[:2])}."
    )

    return {
        "final_url": f"https://{domain}",
        "http_status": 200,
        "is_alive": True,
        "is_parked": False,
        "is_waf_protected": False,
        "fail_reason": "",
        "page_title": f"{name_label} | {ind_label}",
        "homepage_text": homepage_text,
        "tech_stack_json": techs,
        "mx_provider": mx_provider,
        "careers_url": careers_url,
        "has_open_jobs": has_jobs,
        "jobs_snippet": jobs_snippet,
    }


async def _check_domain_live(domain: str, client: httpx.AsyncClient) -> dict[str, Any]:
    has_addr, mx_provider = await asyncio.to_thread(_dns_lookup, domain)
    if not has_addr:
        return {
            "final_url": "",
            "http_status": 0,
            "is_alive": False,
            "is_parked": False,
            "is_waf_protected": False,
            "fail_reason": "DNS lookup failed (no A/AAAA record)",
            "page_title": "",
            "homepage_text": "",
            "tech_stack_json": [],
            "mx_provider": mx_provider,
            "careers_url": "",
            "has_open_jobs": False,
            "jobs_snippet": "",
        }

    last_err = ""
    resp: httpx.Response | None = None
    for scheme in ("https", "http"):
        url = f"{scheme}://{domain}"
        try:
            resp = await client.get(url)
            break
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            last_err = type(exc).__name__
            continue

    if resp is None:
        return {
            "final_url": "",
            "http_status": 0,
            "is_alive": False,
            "is_parked": False,
            "is_waf_protected": False,
            "fail_reason": f"Site unreachable ({last_err or 'connection error'})",
            "page_title": "",
            "homepage_text": "",
            "tech_stack_json": [],
            "mx_provider": mx_provider,
            "careers_url": "",
            "has_open_jobs": False,
            "jobs_snippet": "",
        }

    status = resp.status_code
    headers_low = {k.lower(): v.lower() for k, v in resp.headers.items()}
    server_hdr = headers_low.get("server", "")
    final_url = str(resp.url)
    html = resp.text or ""

    is_waf = status in (403, 429, 503) and (
        "cloudflare" in server_hdr
        or "cf-ray" in headers_low
        or "akamai" in server_hdr
        or "incapsula" in server_hdr
    )
    if is_waf:
        techs = ["Cloudflare"] if "cloudflare" in server_hdr or "cf-ray" in headers_low else []
        if mx_provider in ("Google Workspace", "Microsoft 365"):
            techs.append(mx_provider)
        return {
            "final_url": final_url,
            "http_status": status,
            "is_alive": True,
            "is_parked": False,
            "is_waf_protected": True,
            "fail_reason": "",
            "page_title": f"{domain} (WAF protected)",
            "homepage_text": "",
            "tech_stack_json": techs,
            "mx_provider": mx_provider,
            "careers_url": "",
            "has_open_jobs": False,
            "jobs_snippet": "",
        }

    if status >= 400:
        return {
            "final_url": final_url,
            "http_status": status,
            "is_alive": False,
            "is_parked": False,
            "is_waf_protected": False,
            "fail_reason": f"HTTP {status}",
            "page_title": "",
            "homepage_text": "",
            "tech_stack_json": [],
            "mx_provider": mx_provider,
            "careers_url": "",
            "has_open_jobs": False,
            "jobs_snippet": "",
        }

    title, page_text = _extract_page_text(html)
    check_blob = f"{final_url} {title} {page_text}".lower()
    is_parked = any(sig in check_blob for sig in _PARKED_SIGNATURES) or len(page_text.strip()) < 35
    if is_parked:
        return {
            "final_url": final_url,
            "http_status": status,
            "is_alive": False,
            "is_parked": True,
            "is_waf_protected": False,
            "fail_reason": "Parked, for-sale, or empty domain",
            "page_title": title,
            "homepage_text": page_text[:1000],
            "tech_stack_json": [],
            "mx_provider": mx_provider,
            "careers_url": "",
            "has_open_jobs": False,
            "jobs_snippet": "",
        }

    techs, careers_url, has_open_jobs, jobs_snippet = _detect_tech_and_careers(
        html, final_url, mx_provider
    )
    return {
        "final_url": final_url,
        "http_status": status,
        "is_alive": True,
        "is_parked": False,
        "is_waf_protected": False,
        "fail_reason": "",
        "page_title": title,
        "homepage_text": page_text,
        "tech_stack_json": techs,
        "mx_provider": mx_provider,
        "careers_url": careers_url,
        "has_open_jobs": has_open_jobs,
        "jobs_snippet": jobs_snippet,
    }


def _apply_company_result(
    conn: psycopg.Connection,
    company_id: int,
    domain: str,
    data: dict[str, Any],
    save_cache: bool,
) -> None:
    now = utc_now()
    raw_techs = data.get("tech_stack_json", [])
    techs_list = raw_techs if isinstance(raw_techs, list) else []

    if save_cache:
        conn.execute(
            """
            INSERT INTO domains_cache (
                domain, final_url, http_status, is_alive, is_parked, is_waf_protected,
                fail_reason, page_title, homepage_text, tech_stack_json, mx_provider,
                careers_url, has_open_jobs, jobs_snippet, checked_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (domain) DO UPDATE SET
                final_url = EXCLUDED.final_url,
                http_status = EXCLUDED.http_status,
                is_alive = EXCLUDED.is_alive,
                is_parked = EXCLUDED.is_parked,
                is_waf_protected = EXCLUDED.is_waf_protected,
                fail_reason = EXCLUDED.fail_reason,
                page_title = EXCLUDED.page_title,
                homepage_text = EXCLUDED.homepage_text,
                tech_stack_json = EXCLUDED.tech_stack_json,
                mx_provider = EXCLUDED.mx_provider,
                careers_url = EXCLUDED.careers_url,
                has_open_jobs = EXCLUDED.has_open_jobs,
                jobs_snippet = EXCLUDED.jobs_snippet,
                checked_at = EXCLUDED.checked_at
            """,
            (
                domain,
                data.get("final_url", ""),
                data.get("http_status"),
                bool(data.get("is_alive", False)),
                bool(data.get("is_parked", False)),
                bool(data.get("is_waf_protected", False)),
                data.get("fail_reason", ""),
                data.get("page_title", ""),
                data.get("homepage_text", ""),
                jsonb(techs_list),
                data.get("mx_provider", ""),
                data.get("careers_url", ""),
                bool(data.get("has_open_jobs", False)),
                data.get("jobs_snippet", ""),
                now,
            ),
        )

    if bool(data.get("is_alive", False)):
        domain_status = "alive"
    elif bool(data.get("is_parked", False)):
        domain_status = "parked"
    else:
        domain_status = "dead"

    excerpt = (data.get("homepage_text") or "")[:900]
    conn.execute(
        """
        UPDATE batch_companies
        SET domain_status = %s, fail_reason = %s, page_title = %s, homepage_excerpt = %s,
            tech_stack_json = %s, mx_provider = %s, careers_url = %s, has_open_jobs = %s,
            jobs_snippet = %s, updated_at = %s
        WHERE id = %s
        """,
        (
            domain_status,
            data.get("fail_reason", ""),
            data.get("page_title", ""),
            excerpt,
            jsonb(techs_list),
            data.get("mx_provider", ""),
            data.get("careers_url", ""),
            bool(data.get("has_open_jobs", False)),
            data.get("jobs_snippet", ""),
            now,
            company_id,
        ),
    )

    if domain_status != "alive":
        conn.execute(
            """
            UPDATE leads
            SET delivery_status = 'excluded_domain', updated_at = %s
            WHERE company_id = %s AND dedup_status = 'active' AND delivery_status = 'candidate'
            """,
            (now, company_id),
        )


async def run_check_domains(ctx: JobContext) -> None:
    dry_run = get_effective_dry_run()
    with db_session() as conn:
        pending = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, domain, clean_company_name, industry
                FROM batch_companies
                WHERE batch_id = %s AND domain_status = 'pending'
                ORDER BY id ASC
                """,
                (ctx.batch_id,),
            ).fetchall()
        ]

    if not pending:
        await ctx.set_total(0, "No pending domains to check.")
        return

    mode_label = "test mode (simulated)" if dry_run else "live mode (DNS + HTTP)"
    await ctx.set_total(
        len(pending), f"Checking {len(pending)} unique domains in {mode_label}..."
    )

    sem = asyncio.Semaphore(20)
    cache_hits = 0

    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=httpx.Timeout(10.0),
        headers={"User-Agent": _USER_AGENT, "Accept-Language": "en-US,en;q=0.9,pt-BR;q=0.8"},
        verify=False,
    ) as client:

        async def _worker(comp: dict[str, Any]) -> None:
            nonlocal cache_hits
            if ctx.is_cancelled:
                return
            async with sem:
                if ctx.is_cancelled:
                    return
                domain = comp["domain"]
                comp_id = int(comp["id"])

                cached_data: dict[str, Any] | None = None
                if not dry_run:
                    with db_session() as conn:
                        row = conn.execute(
                            "SELECT * FROM domains_cache WHERE domain = %s", (domain,)
                        ).fetchone()
                        if row and _is_cache_fresh(row["checked_at"], settings.cache_ttl_days):
                            cached_data = dict(row)

                if cached_data is not None:
                    cache_hits += 1
                    with db_session() as conn:
                        _apply_company_result(conn, comp_id, domain, cached_data, save_cache=False)
                    await ctx.advance(
                        succeeded=bool(cached_data.get("is_alive")),
                        message=f"[cache] {domain} -> {'live' if cached_data.get('is_alive') else 'offline'}",
                    )
                    return

                if dry_run:
                    data = _simulate_domain(domain, comp["clean_company_name"], comp["industry"])
                    await asyncio.sleep(0.02)
                else:
                    data = await _check_domain_live(domain, client)

                with db_session() as conn:
                    _apply_company_result(conn, comp_id, domain, data, save_cache=True)

                alive = bool(data.get("is_alive"))
                detail = "live" if alive else (data.get("fail_reason") or "offline")
                await ctx.advance(succeeded=alive, message=f"{domain} -> {detail}")

        await asyncio.gather(*(_worker(c) for c in pending))

    if cache_hits:
        await ctx.log(f"Reused {cache_hits} domains from shared cache ({settings.cache_ttl_days}d).")
    await ctx.log("Website check finished.")
