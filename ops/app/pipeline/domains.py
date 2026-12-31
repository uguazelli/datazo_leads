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
from app.pipeline.firecrawl import is_firecrawl_enabled, scrape_url_firecrawl

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

_MAX_PAGE_TEXT_CHARS = 4000
_THIN_TEXT_THRESHOLD = 180

_JS_SHELL_MARKERS = re.compile(
    r'id=["\'](?:root|app|__next|__nuxt|svelte|gatsby-focus-wrapper)["\']'
    r"|enable javascript|you need to enable javascript|javascript is required"
    r"|window\.__INITIAL_STATE__|__NEXT_DATA__|data-reactroot"
    r"|wix-warmup-data|framer-appear-id",
    re.I,
)

_BOILERPLATE_ID_CLASS_RE = re.compile(
    r"(?:cookie|consent|gdpr|onetrust|cybot|banner|navbar|mega-?menu|skip-?to-?content)",
    re.I,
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

    for tag in soup(["script", "style", "noscript", "svg", "iframe", "template"]):
        tag.decompose()

    body_root = soup.body if soup.body is not None else soup
    full_body_text = re.sub(r"\s+", " ", body_root.get_text(" ", strip=True)).strip()

    # Prefer <main> or <article> when substantial
    main_candidate = ""
    main_el = soup.find("main") or soup.find("article")
    if main_el is not None:
        main_candidate = re.sub(r"\s+", " ", main_el.get_text(" ", strip=True)).strip()

    if len(main_candidate) >= _THIN_TEXT_THRESHOLD:
        best_text = main_candidate
    else:
        for tag in soup.find_all(["nav", "footer", "header", "aside"]):
            tag.decompose()
        for tag in soup.find_all(attrs={"role": re.compile(r"^(?:navigation|banner|contentinfo|complementary)$", re.I)}):
            if tag.name not in ("html", "body"):
                tag.decompose()
        for tag in list(soup.find_all(["div", "section", "aside", "form"])):
            if tag.attrs is None:
                continue
            attr_id = str(tag.get("id") or "")
            raw_cls = tag.get("class") or []
            attr_cls = " ".join(str(c) for c in raw_cls) if isinstance(raw_cls, list) else str(raw_cls)
            if _BOILERPLATE_ID_CLASS_RE.search(f"{attr_id} {attr_cls}"):
                tag.decompose()
        body_after = soup.body if soup.body is not None else soup
        cleaned_text = re.sub(r"\s+", " ", body_after.get_text(" ", strip=True)).strip()
        best_text = cleaned_text if len(cleaned_text) >= 120 else full_body_text

    parts: list[str] = []
    for p in (title, meta_desc):
        if p:
            parts.append(p)
    if best_text:
        if title and best_text.lower().startswith(title.lower()):
            trimmed = best_text[len(title):].lstrip(" —-|:")
            if trimmed:
                parts.append(trimmed)
        else:
            parts.append(best_text)

    combined = " — ".join(parts)
    return title, combined[:_MAX_PAGE_TEXT_CHARS]


def _looks_like_js_shell(html: str, page_text: str) -> bool:
    if len(page_text.strip()) >= _THIN_TEXT_THRESHOLD:
        return False
    if _JS_SHELL_MARKERS.search(html or ""):
        return True
    return (html or "").lower().count("<script") >= 2


def _build_firecrawl_result(
    fc: dict[str, Any],
    domain: str,
    fallback_html: str,
    mx_provider: str,
) -> dict[str, Any]:
    raw_html = str(fc.get("raw_html") or "")
    final_url = str(fc.get("final_url") or f"https://{domain}")
    title = str(fc.get("title") or "").strip()[:200]
    description = str(fc.get("description") or "").strip()
    page_status = int(fc.get("page_status_code") or 200)

    md_raw = str(fc.get("markdown") or "")
    md_text = re.sub(r"\s+", " ", md_raw).strip()
    if not md_text and raw_html:
        extracted_title, md_text = _extract_page_text(raw_html)
        if not title:
            title = extracted_title
    elif not title and raw_html:
        extracted_title, _ = _extract_page_text(raw_html)
        title = extracted_title

    parts = [p for p in (title, description, md_text) if p]
    combined = " — ".join(parts)[:_MAX_PAGE_TEXT_CHARS]
    check_blob = f"{final_url} {title} {combined}".lower()
    is_parked = any(sig in check_blob for sig in _PARKED_SIGNATURES) or len(combined.strip()) < 35
    if is_parked:
        return {
            "final_url": final_url,
            "http_status": page_status,
            "is_alive": False,
            "is_parked": True,
            "is_waf_protected": False,
            "fail_reason": "Parked, for-sale, or empty domain",
            "page_title": title,
            "homepage_text": combined[:1000],
            "tech_stack_json": [],
            "mx_provider": mx_provider,
            "careers_url": "",
            "has_open_jobs": False,
            "jobs_snippet": "",
            "scrape_source": "firecrawl",
        }

    scan_html = raw_html or fallback_html or ""
    techs, careers_url, has_open_jobs, jobs_snippet = _detect_tech_and_careers(
        scan_html, final_url, mx_provider
    )
    return {
        "final_url": final_url,
        "http_status": page_status,
        "is_alive": True,
        "is_parked": False,
        "is_waf_protected": False,
        "fail_reason": "",
        "page_title": title or domain,
        "homepage_text": combined,
        "tech_stack_json": techs,
        "mx_provider": mx_provider,
        "careers_url": careers_url,
        "has_open_jobs": has_open_jobs,
        "jobs_snippet": jobs_snippet,
        "scrape_source": "firecrawl",
    }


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
            "scrape_source": "simulated",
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
            "scrape_source": "simulated",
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
        "scrape_source": "simulated",
    }


async def _try_firecrawl(
    target_url: str,
    domain: str,
    fallback_html: str,
    mx_provider: str,
    firecrawl_client: httpx.AsyncClient,
    firecrawl_sem: asyncio.Semaphore | None,
    firecrawl_state: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if firecrawl_state is not None and firecrawl_state.get("exhausted"):
        return None

    async def _run_call() -> dict[str, Any]:
        if firecrawl_state is not None and firecrawl_state.get("exhausted"):
            return {"ok": False, "credits_exhausted": True}
        if firecrawl_state is not None:
            firecrawl_state["attempted"] = int(firecrawl_state.get("attempted", 0)) + 1
        return await scrape_url_firecrawl(firecrawl_client, target_url)

    if firecrawl_sem is not None:
        async with firecrawl_sem:
            fc = await _run_call()
    else:
        fc = await _run_call()

    if fc.get("credits_exhausted"):
        if firecrawl_state is not None:
            firecrawl_state["exhausted"] = True
        return None
    if not fc.get("ok"):
        return None

    if firecrawl_state is not None:
        firecrawl_state["credits"] = int(firecrawl_state.get("credits", 0)) + int(fc.get("credits_used") or 0)
    result = _build_firecrawl_result(fc, domain, fallback_html, mx_provider)
    if result.get("is_alive") and firecrawl_state is not None:
        firecrawl_state["rescued"] = int(firecrawl_state.get("rescued", 0)) + 1
    return result


async def _check_domain_live(
    domain: str,
    client: httpx.AsyncClient,
    firecrawl_client: httpx.AsyncClient | None = None,
    firecrawl_sem: asyncio.Semaphore | None = None,
    firecrawl_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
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
            "scrape_source": "http",
        }

    fc_enabled = bool(
        firecrawl_client is not None
        and is_firecrawl_enabled()
        and not (firecrawl_state or {}).get("exhausted")
    )
    if fc_enabled and settings.firecrawl_normalized_mode == "always" and firecrawl_client is not None:
        fc_result = await _try_firecrawl(
            f"https://{domain}",
            domain,
            "",
            mx_provider,
            firecrawl_client,
            firecrawl_sem,
            firecrawl_state,
        )
        if fc_result is not None:
            return fc_result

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
            "scrape_source": "http",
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
    is_block_status = status in (403, 429)

    title = ""
    page_text = ""
    explicit_parked = False
    is_js_shell = False
    is_thin_html = False
    if status < 400:
        title, page_text = _extract_page_text(html)
        check_blob = f"{final_url} {title} {page_text}".lower()
        explicit_parked = any(sig in check_blob for sig in _PARKED_SIGNATURES)
        is_js_shell = (not explicit_parked) and _looks_like_js_shell(html, page_text)
        is_thin_html = (not explicit_parked) and (len(page_text.strip()) < _THIN_TEXT_THRESHOLD)

    should_try_firecrawl = (
        fc_enabled
        and settings.firecrawl_normalized_mode == "fallback"
        and (is_waf or is_block_status or is_js_shell or is_thin_html)
    )
    if should_try_firecrawl and firecrawl_client is not None:
        fc_result = await _try_firecrawl(
            final_url or f"https://{domain}",
            domain,
            html,
            mx_provider,
            firecrawl_client,
            firecrawl_sem,
            firecrawl_state,
        )
        if fc_result is not None:
            return fc_result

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
            "scrape_source": "http",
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
            "scrape_source": "http",
        }

    if explicit_parked or (len(page_text.strip()) < 35 and not is_js_shell):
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
            "scrape_source": "http",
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
        "page_title": title or (f"{domain} (JS rendered)" if is_js_shell else ""),
        "homepage_text": page_text,
        "tech_stack_json": techs,
        "mx_provider": mx_provider,
        "careers_url": careers_url,
        "has_open_jobs": has_open_jobs,
        "jobs_snippet": jobs_snippet,
        "scrape_source": "http",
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

    scrape_source = str(data.get("scrape_source") or "http")

    if save_cache:
        conn.execute(
            """
            INSERT INTO domains_cache (
                domain, final_url, http_status, is_alive, is_parked, is_waf_protected,
                fail_reason, page_title, homepage_text, tech_stack_json, mx_provider,
                careers_url, has_open_jobs, jobs_snippet, scrape_source, checked_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                scrape_source = EXCLUDED.scrape_source,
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
                scrape_source,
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
            jobs_snippet = %s, scrape_source = %s, updated_at = %s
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
            scrape_source,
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

    use_fc = (not dry_run) and is_firecrawl_enabled()
    if dry_run:
        mode_label = "test mode (simulated)"
    elif use_fc:
        fc_label = "self-hosted" if settings.firecrawl_is_self_hosted else "Cloud"
        mode_label = f"live mode (DNS + HTTP + Firecrawl {fc_label} {settings.firecrawl_normalized_mode})"
    else:
        mode_label = "live mode (DNS + HTTP)"

    await ctx.set_total(
        len(pending), f"Checking {len(pending)} unique domains in {mode_label}..."
    )

    sem = asyncio.Semaphore(20)
    firecrawl_sem = asyncio.Semaphore(max(1, int(settings.firecrawl_concurrency)))
    firecrawl_state: dict[str, Any] = {
        "exhausted": False,
        "attempted": 0,
        "rescued": 0,
        "credits": 0,
    }
    cache_hits = 0

    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=httpx.Timeout(10.0),
        headers={"User-Agent": _USER_AGENT, "Accept-Language": "en-US,en;q=0.9,pt-BR;q=0.8"},
        verify=False,
    ) as client:
        fc_client: httpx.AsyncClient | None = None
        if use_fc:
            fc_client = httpx.AsyncClient(
                timeout=httpx.Timeout(float(settings.firecrawl_timeout_seconds) + 5.0)
            )
        try:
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
                        data = await _check_domain_live(
                            domain,
                            client,
                            firecrawl_client=fc_client,
                            firecrawl_sem=firecrawl_sem,
                            firecrawl_state=firecrawl_state,
                        )

                    with db_session() as conn:
                        _apply_company_result(conn, comp_id, domain, data, save_cache=True)

                    alive = bool(data.get("is_alive"))
                    src_tag = " [firecrawl]" if data.get("scrape_source") == "firecrawl" else ""
                    detail = "live" if alive else (data.get("fail_reason") or "offline")
                    await ctx.advance(succeeded=alive, message=f"{domain}{src_tag} -> {detail}")

            await asyncio.gather(*(_worker(c) for c in pending))
        finally:
            if fc_client is not None:
                await fc_client.aclose()

    if cache_hits:
        await ctx.log(f"Reused {cache_hits} domains from shared cache ({settings.cache_ttl_days}d).")
    if firecrawl_state["attempted"] > 0:
        await ctx.log(
            f"Firecrawl rescued {firecrawl_state['rescued']}/{firecrawl_state['attempted']} domains "
            f"({firecrawl_state['credits']} credits; cached {settings.cache_ttl_days}d)."
        )
    if firecrawl_state["exhausted"]:
        await ctx.log(
            "Firecrawl credits exhausted (HTTP 402) — remaining domains used free HTTP fallback."
        )
    await ctx.log("Website check finished.")
