from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote_plus, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.config import settings
from app.db import db_session, ensure_json, get_effective_dry_run, jsonb, utc_now
from app.job_runner import JobContext

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_MAX_JOBS = 30

_ATS_URL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Greenhouse", re.compile(r"(?:boards|job-boards)\.greenhouse\.io/(?:embed/job_board\?for=)?([a-zA-Z0-9_\-]+)", re.I)),
    ("Lever", re.compile(r"jobs\.lever\.co/([a-zA-Z0-9_\-\.]+)", re.I)),
    ("Ashby", re.compile(r"jobs\.ashbyhq\.com/([a-zA-Z0-9_\-\.]+)", re.I)),
    ("Workable", re.compile(r"apply\.workable\.com/([a-zA-Z0-9_\-]+)", re.I)),
    ("SmartRecruiters", re.compile(r"jobs\.smartrecruiters\.com/([a-zA-Z0-9_\-]+)", re.I)),
    ("Breezy HR", re.compile(r"([a-zA-Z0-9\-]+)\.breezy\.hr", re.I)),
    ("Gupy", re.compile(r"([a-zA-Z0-9\-]+)\.gupy\.io", re.I)),
)

_GENERIC_NAV_TITLES = frozenset({
    "careers", "jobs", "open positions", "join us", "work with us", "about",
    "home", "apply", "apply now", "learn more", "view all", "see all", "back",
    "carreiras", "vagas", "trabalhe conosco", "saiba mais", "ver todas",
    "privacy policy", "terms", "contact", "blog", "login", "sign in",
})


def _is_cache_fresh(fetched_at: Any, ttl_days: int) -> bool:
    if not fetched_at:
        return False
    try:
        dt = (
            fetched_at
            if isinstance(fetched_at, datetime)
            else datetime.fromisoformat(str(fetched_at).replace("Z", "+00:00"))
        )
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - dt < timedelta(days=ttl_days)
    except ValueError:
        return False


def detect_ats_from_url(url: str) -> tuple[str, str]:
    raw = (url or "").strip()
    if not raw:
        return "", ""
    for ats_name, pattern in _ATS_URL_PATTERNS:
        m = pattern.search(raw)
        if m:
            slug = m.group(1).strip("/").lower()
            if slug and slug not in ("www", "jobs", "careers", "embed", "v1", "api"):
                return ats_name, slug
    return "", ""


def _norm_job(
    title: str,
    ats: str,
    url: str = "",
    department: str = "",
    location: str = "",
    posted_at: str = "",
) -> dict[str, str]:
    return {
        "title": re.sub(r"\s+", " ", str(title or "")).strip()[:140],
        "department": re.sub(r"\s+", " ", str(department or "")).strip()[:80],
        "location": re.sub(r"\s+", " ", str(location or "")).strip()[:80],
        "url": str(url or "").strip()[:500],
        "posted_at": str(posted_at or "").strip()[:40],
        "ats": ats,
    }


def parse_greenhouse_payload(data: dict[str, Any], slug: str) -> list[dict[str, str]]:
    jobs: list[dict[str, str]] = []
    for item in (data.get("jobs") or [])[:_MAX_JOBS]:
        title = item.get("title") or ""
        if not title:
            continue
        depts = item.get("departments") or []
        dept = depts[0].get("name", "") if depts and isinstance(depts[0], dict) else ""
        loc = item.get("location", {}).get("name", "") if isinstance(item.get("location"), dict) else ""
        url = item.get("absolute_url") or f"https://boards.greenhouse.io/{slug}"
        posted = str(item.get("updated_at") or item.get("first_published") or "")
        jobs.append(_norm_job(title, "Greenhouse", url, dept, loc, posted))
    return jobs


def parse_lever_payload(data: list[dict[str, Any]], slug: str) -> list[dict[str, str]]:
    jobs: list[dict[str, str]] = []
    for item in (data or [])[:_MAX_JOBS]:
        if not isinstance(item, dict):
            continue
        title = item.get("text") or ""
        if not title:
            continue
        cats = item.get("categories") or {}
        dept = cats.get("team") or cats.get("department") or ""
        loc = cats.get("location") or ""
        url = item.get("hostedUrl") or f"https://jobs.lever.co/{slug}"
        created_ms = item.get("createdAt")
        posted = ""
        if isinstance(created_ms, (int, float)) and created_ms > 0:
            posted = datetime.fromtimestamp(created_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        jobs.append(_norm_job(title, "Lever", url, dept, loc, posted))
    return jobs


def parse_ashby_payload(data: dict[str, Any], slug: str) -> list[dict[str, str]]:
    jobs: list[dict[str, str]] = []
    for item in (data.get("jobs") or [])[:_MAX_JOBS]:
        if not isinstance(item, dict):
            continue
        title = item.get("title") or ""
        if not title:
            continue
        dept = item.get("department") or item.get("team") or ""
        loc = item.get("location") or ""
        url = item.get("jobUrl") or f"https://jobs.ashbyhq.com/{slug}"
        posted = str(item.get("publishedAt") or "")
        jobs.append(_norm_job(title, "Ashby", url, dept, loc, posted))
    return jobs


def parse_workable_payload(data: dict[str, Any], slug: str) -> list[dict[str, str]]:
    jobs: list[dict[str, str]] = []
    for item in (data.get("jobs") or [])[:_MAX_JOBS]:
        if not isinstance(item, dict):
            continue
        title = item.get("title") or ""
        if not title:
            continue
        dept = item.get("department") or ""
        loc_parts = [item.get("city") or "", item.get("country") or ""]
        loc = ", ".join(p for p in loc_parts if p)
        url = item.get("url") or item.get("shortlink") or f"https://apply.workable.com/{slug}"
        posted = str(item.get("published_on") or "")
        jobs.append(_norm_job(title, "Workable", url, dept, loc, posted))
    return jobs


def parse_smartrecruiters_payload(data: dict[str, Any], slug: str) -> list[dict[str, str]]:
    jobs: list[dict[str, str]] = []
    for item in (data.get("content") or [])[:_MAX_JOBS]:
        if not isinstance(item, dict):
            continue
        title = item.get("name") or ""
        if not title:
            continue
        dept = (item.get("department") or {}).get("label", "") if isinstance(item.get("department"), dict) else ""
        loc_obj = item.get("location") or {}
        loc = ", ".join(p for p in (loc_obj.get("city", ""), loc_obj.get("country", "")) if p)
        job_id = item.get("id") or ""
        url = f"https://jobs.smartrecruiters.com/{slug}/{job_id}" if job_id else f"https://jobs.smartrecruiters.com/{slug}"
        posted = str(item.get("releasedDate") or "")
        jobs.append(_norm_job(title, "SmartRecruiters", url, dept, loc, posted))
    return jobs


def parse_breezy_payload(data: list[dict[str, Any]], slug: str) -> list[dict[str, str]]:
    jobs: list[dict[str, str]] = []
    for item in (data or [])[:_MAX_JOBS]:
        if not isinstance(item, dict):
            continue
        title = item.get("name") or ""
        if not title:
            continue
        dept = item.get("department") or ""
        loc_obj = item.get("location") or {}
        loc = loc_obj.get("name", "") if isinstance(loc_obj, dict) else ""
        url = item.get("url") or f"https://{slug}.breezy.hr"
        posted = str(item.get("published_date") or "")
        jobs.append(_norm_job(title, "Breezy HR", url, dept, loc, posted))
    return jobs


def parse_gupy_html(html: str, base_url: str) -> list[dict[str, str]]:
    jobs: list[dict[str, str]] = []
    soup = BeautifulSoup(html, "lxml")

    # 1. Try __NEXT_DATA__ JSON (common on Gupy career pages)
    next_script = soup.find("script", id="__NEXT_DATA__")
    if next_script and next_script.string:
        try:
            payload = json.loads(next_script.string)
            page_props = payload.get("props", {}).get("pageProps", {})
            raw_jobs = page_props.get("jobs") or page_props.get("jobList") or []
            if isinstance(raw_jobs, list):
                for item in raw_jobs[:_MAX_JOBS]:
                    if not isinstance(item, dict):
                        continue
                    title = item.get("name") or item.get("title") or ""
                    if not title:
                        continue
                    url = item.get("jobUrl") or item.get("url") or base_url
                    if url.startswith("/"):
                        url = urljoin(base_url, url)
                    dept = item.get("departmentName") or item.get("department") or ""
                    loc = item.get("city") or ""
                    posted = str(item.get("publishedDate") or "")
                    jobs.append(_norm_job(title, "Gupy", url, dept, loc, posted))
                if jobs:
                    return jobs
        except (json.JSONDecodeError, TypeError, AttributeError):
            pass

    # 2. Fallback: parse job detail links (/jobs/<id>)
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"])
        if "/jobs/" not in href:
            continue
        title = a.get_text(" ", strip=True)
        if not title or len(title) < 4 or title.lower() in _GENERIC_NAV_TITLES:
            continue
        key = title.lower()
        if key in seen:
            continue
        seen.add(key)
        jobs.append(_norm_job(title, "Gupy", urljoin(base_url, href)))
        if len(jobs) >= _MAX_JOBS:
            break
    return jobs


def parse_json_ld_jobs(html: str, base_url: str) -> list[dict[str, str]]:
    """Extracts Schema.org JobPosting objects from <script type='application/ld+json'>."""
    jobs: list[dict[str, str]] = []
    soup = BeautifulSoup(html, "lxml")

    def _collect(obj: Any) -> None:
        if len(jobs) >= _MAX_JOBS:
            return
        if isinstance(obj, list):
            for el in obj:
                _collect(el)
            return
        if not isinstance(obj, dict):
            return
        if "@graph" in obj and isinstance(obj["@graph"], list):
            _collect(obj["@graph"])
        t = obj.get("@type")
        is_job = (t == "JobPosting") or (isinstance(t, list) and "JobPosting" in t)
        if is_job:
            title = str(obj.get("title") or "").strip()
            if title:
                url = str(obj.get("url") or base_url)
                if url.startswith("/"):
                    url = urljoin(base_url, url)
                dept = str(obj.get("occupationalCategory") or "")
                loc = ""
                job_loc = obj.get("jobLocation")
                if isinstance(job_loc, dict):
                    addr = job_loc.get("address") or {}
                    if isinstance(addr, dict):
                        loc = ", ".join(p for p in (addr.get("addressLocality", ""), addr.get("addressCountry", "")) if p)
                posted = str(obj.get("datePosted") or "")
                jobs.append(_norm_job(title, "Careers page", url, dept, loc, posted))

    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        if not script.string:
            continue
        try:
            _collect(json.loads(script.string))
        except (json.JSONDecodeError, TypeError):
            continue
    return jobs


def _parse_generic_job_links(html: str, base_url: str) -> list[dict[str, str]]:
    soup = BeautifulSoup(html, "lxml")
    jobs: list[dict[str, str]] = []
    seen: set[str] = set()
    role_hints = re.compile(
        r"\b(engineer|developer|manager|director|head|vp|lead|specialist|analyst|"
        r"account executive|sdr|bdr|sales|marketing|growth|designer|product|"
        r"operations|revops|recruiter|finance|customer success|support|"
        r"engenheiro|desenvolvedor|gerente|diretor|coordenador|analista|vendas|comercial)\b",
        re.I,
    )
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not re.search(r"/(?:jobs|careers|positions|roles|openings|vagas)/[^/\s#?]+", href, re.I):
            continue
        text = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
        if not text or len(text) < 5 or len(text) > 100 or text.lower() in _GENERIC_NAV_TITLES:
            continue
        if not role_hints.search(text):
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        jobs.append(_norm_job(text, "Careers page", urljoin(base_url, href)))
        if len(jobs) >= _MAX_JOBS:
            break
    return jobs


async def _fetch_ats_jobs(
    client: httpx.AsyncClient, ats_name: str, slug: str, fallback_url: str = ""
) -> list[dict[str, str]]:
    try:
        if ats_name == "Greenhouse":
            r = await client.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", params={"content": "false"})
            if r.status_code == 200:
                return parse_greenhouse_payload(r.json(), slug)
        elif ats_name == "Lever":
            r = await client.get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
            if r.status_code == 200:
                return parse_lever_payload(r.json(), slug)
        elif ats_name == "Ashby":
            r = await client.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
            if r.status_code == 200:
                return parse_ashby_payload(r.json(), slug)
        elif ats_name == "Workable":
            r = await client.get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
            if r.status_code == 200:
                return parse_workable_payload(r.json(), slug)
        elif ats_name == "SmartRecruiters":
            r = await client.get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings", params={"limit": 30})
            if r.status_code == 200:
                return parse_smartrecruiters_payload(r.json(), slug)
        elif ats_name == "Breezy HR":
            r = await client.get(f"https://{slug}.breezy.hr/json")
            if r.status_code == 200:
                return parse_breezy_payload(r.json(), slug)
        elif ats_name == "Gupy":
            target = fallback_url or f"https://{slug}.gupy.io"
            r = await client.get(target)
            if r.status_code == 200:
                return parse_gupy_html(r.text, str(r.url))
    except Exception:
        pass
    return []


async def _fetch_careers_and_jobs(
    client: httpx.AsyncClient,
    domain: str,
    careers_url: str,
) -> tuple[str, str, list[dict[str, str]]]:
    """Returns (ats_name, effective_careers_url, jobs_list)."""
    # 1. Direct ATS URL already found on homepage
    ats_name, slug = detect_ats_from_url(careers_url)
    if ats_name and slug:
        jobs = await _fetch_ats_jobs(client, ats_name, slug, careers_url)
        return ats_name, careers_url, jobs

    # 2. Try careers_url or common fallback /careers
    candidates = [careers_url] if careers_url else [f"https://{domain}/careers", f"https://{domain}/jobs"]
    for url in candidates:
        if not url:
            continue
        try:
            resp = await client.get(url)
            if resp.status_code >= 400 or not resp.text:
                continue
            final_url = str(resp.url)
            html = resp.text

            # Check for embedded ATS link or iframe inside the careers page
            for found_ats, pat in _ATS_URL_PATTERNS:
                m = pat.search(html)
                if m:
                    found_slug = m.group(1).strip("/").lower()
                    if found_slug and found_slug not in ("www", "jobs", "careers", "embed"):
                        jobs = await _fetch_ats_jobs(client, found_ats, found_slug, final_url)
                        if jobs:
                            return found_ats, final_url, jobs

            # Check Schema.org JobPosting
            ld_jobs = parse_json_ld_jobs(html, final_url)
            if ld_jobs:
                return "Careers page", final_url, ld_jobs

            # Fallback: structured role links
            link_jobs = _parse_generic_job_links(html, final_url)
            if link_jobs:
                return "Careers page", final_url, link_jobs

            return "", final_url, []
        except Exception:
            continue

    return "", careers_url, []


async def _fetch_searchapi_ads(client: httpx.AsyncClient, domain: str) -> dict[str, Any]:
    api_key = settings.searchapi_api_key.strip()
    if not api_key:
        return {}
    try:
        resp = await client.get(
            "https://www.searchapi.io/api/v1/search",
            params={
                "engine": "google_ads_transparency_center",
                "domain": domain,
                "api_key": api_key,
            },
            timeout=httpx.Timeout(12.0),
        )
        if resp.status_code != 200:
            return {}
        data = resp.json()
        creatives = data.get("ad_creatives") or []
        if not isinstance(creatives, list) or not creatives:
            return {}
        formats: list[str] = []
        for cr in creatives[:20]:
            fmt = str(cr.get("format") or "").strip().title()
            if fmt and fmt not in formats:
                formats.append(fmt)
        total = int(data.get("search_information", {}).get("total_results") or len(creatives))
        fmt_str = " & ".join(formats[:2]) if formats else "Search & Display"
        ads_url = f"https://adstransparency.google.com/?domain={quote_plus(domain)}"
        return {
            "provider": "Google Ads",
            "active_ads_count": max(total, len(creatives)),
            "formats": formats,
            "summary": fmt_str,
            "ads_url": ads_url,
        }
    except Exception:
        return {}


async def _fetch_meta_ad_library(
    client: httpx.AsyncClient, domain: str, company_name: str
) -> dict[str, Any]:
    token = settings.meta_ad_library_token.strip()
    if not token or not (company_name or domain):
        return {}
    term = (company_name or domain.split(".")[0]).strip()
    try:
        resp = await client.get(
            "https://graph.facebook.com/v21.0/ads_archive",
            params={
                "access_token": token,
                "ad_active_status": "ACTIVE",
                "ad_type": "ALL",
                "search_terms": term,
                "ad_reached_countries": '["US","BR"]',
                "fields": "id,page_name,publisher_platforms,ad_creative_bodies,ad_creative_link_captions",
                "limit": 20,
            },
            timeout=httpx.Timeout(12.0),
        )
        if resp.status_code != 200:
            return {}
        items = (resp.json().get("data") or [])
        dom_low = domain.lower()
        name_low = term.lower()
        matched: list[dict[str, Any]] = []
        for ad in items:
            if not isinstance(ad, dict):
                continue
            captions = " ".join(str(c) for c in (ad.get("ad_creative_link_captions") or [])).lower()
            page_name = str(ad.get("page_name") or "").lower()
            if dom_low in captions or (len(name_low) >= 4 and name_low == page_name):
                matched.append(ad)
        if not matched:
            return {}
        platforms: list[str] = []
        sample_headline = ""
        for ad in matched:
            for p in ad.get("publisher_platforms") or []:
                lbl = "IG" if p == "instagram" else "FB" if p == "facebook" else str(p).title()
                if lbl not in platforms:
                    platforms.append(lbl)
            if not sample_headline and ad.get("ad_creative_bodies"):
                sample_headline = str(ad["ad_creative_bodies"][0]).strip()[:70]
        plat_str = " & ".join(platforms[:2]) if platforms else "Meta"
        ads_url = f"https://www.facebook.com/ads/library/?active_status=active&ad_type=all&q={quote_plus(term)}"
        return {
            "provider": "Meta Ads",
            "active_ads_count": len(matched),
            "platforms": platforms,
            "summary": plat_str,
            "sample_headline": sample_headline,
            "ads_url": ads_url,
        }
    except Exception:
        return {}


def _simulate_company_signals(
    domain: str,
    company_name: str,
    careers_url: str,
    has_open_jobs: bool,
    tech_stack: list[str],
) -> dict[str, Any]:
    h = int(hashlib.md5(f"sig:{domain.lower()}".encode("utf-8")).hexdigest()[:8], 16)
    ats_name, slug = detect_ats_from_url(careers_url)
    if not ats_name:
        ats_name = "Greenhouse" if has_open_jobs else ""
    slug = slug or urlparse(f"https://{domain}").netloc.split(".")[0] or "company"

    jobs: list[dict[str, str]] = []
    if has_open_jobs:
        base_url = careers_url or f"https://boards.greenhouse.io/{slug}"
        role_sets = [
            [
                ("Senior Account Executive", "Sales", "Remote"),
                ("Revenue Operations Manager", "RevOps", "Austin, TX"),
                ("Sales Development Representative", "Sales", "Remote"),
                ("Senior Backend Engineer", "Engineering", "Remote"),
                ("Customer Success Manager", "CS", "New York, NY"),
            ],
            [
                ("Demand Generation Manager", "Marketing", "Remote"),
                ("Paid Media Specialist", "Marketing", "Chicago, IL"),
                ("Account Executive, Mid-Market", "Sales", "Remote"),
                ("Product Designer", "Product", "Remote"),
            ],
            [
                ("Head of Growth", "Growth", "São Paulo, BR"),
                ("Full-Stack Engineer", "Engineering", "Remote"),
                ("SDR Outbound", "Sales", "São Paulo, BR"),
            ],
        ]
        chosen = role_sets[h % len(role_sets)]
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        for idx, (title, dept, loc) in enumerate(chosen):
            jobs.append(
                _norm_job(
                    title=title,
                    ats=ats_name,
                    url=f"{base_url.rstrip('/')}/jobs/{1000 + (h % 900) + idx}",
                    department=dept,
                    location=loc,
                    posted_at=today,
                )
            )

    ads_provider = ""
    active_ads_count = 0
    ads_summary = ""
    ads_url = ""
    ads_details: dict[str, Any] = {}

    has_ad_pixel = any(p in tech_stack for p in ("Google Ads", "Meta Pixel", "LinkedIn Insight", "TikTok Pixel"))
    if has_ad_pixel and (h % 2 == 0):
        if "Google Ads" in tech_stack:
            ads_provider = "Google Ads"
            active_ads_count = 6 + (h % 18)
            ads_summary = "Search & Display"
            ads_url = f"https://adstransparency.google.com/?domain={quote_plus(domain)}"
            ads_details = {"provider": ads_provider, "formats": ["Search", "Display"], "simulated": True}
        else:
            ads_provider = "Meta Ads"
            active_ads_count = 4 + (h % 15)
            ads_summary = "FB & IG"
            ads_url = f"https://www.facebook.com/ads/library/?active_status=active&ad_type=all&q={quote_plus(company_name or domain)}"
            ads_details = {"provider": ads_provider, "platforms": ["FB", "IG"], "simulated": True}

    return {
        "ats_name": ats_name,
        "careers_url": careers_url,
        "open_jobs_json": jobs,
        "open_jobs_count": len(jobs),
        "ads_provider": ads_provider,
        "active_ads_count": active_ads_count,
        "ads_summary": ads_summary,
        "ads_url": ads_url,
        "ads_details_json": ads_details,
    }


def _persist_company_signals(
    conn,
    company_id: int,
    domain: str,
    data: dict[str, Any],
    save_cache: bool,
) -> None:
    now = utc_now()
    jobs = data.get("open_jobs_json") if isinstance(data.get("open_jobs_json"), list) else []
    ads_details = data.get("ads_details_json") if isinstance(data.get("ads_details_json"), dict) else {}
    open_count = int(data.get("open_jobs_count") or len(jobs))
    ads_count = int(data.get("active_ads_count") or 0)
    ats_name = str(data.get("ats_name") or "")
    careers_url = str(data.get("careers_url") or "")
    ads_summary = str(data.get("ads_summary") or "")
    ads_url = str(data.get("ads_url") or "")
    ads_provider = str(data.get("ads_provider") or "")

    if save_cache:
        conn.execute(
            """
            INSERT INTO company_signals_cache (
                domain, ats_name, careers_url, open_jobs_json, open_jobs_count,
                ads_provider, active_ads_count, ads_summary, ads_url, ads_details_json, fetched_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (domain) DO UPDATE SET
                ats_name = EXCLUDED.ats_name,
                careers_url = COALESCE(NULLIF(EXCLUDED.careers_url, ''), company_signals_cache.careers_url),
                open_jobs_json = EXCLUDED.open_jobs_json,
                open_jobs_count = EXCLUDED.open_jobs_count,
                ads_provider = EXCLUDED.ads_provider,
                active_ads_count = EXCLUDED.active_ads_count,
                ads_summary = EXCLUDED.ads_summary,
                ads_url = EXCLUDED.ads_url,
                ads_details_json = EXCLUDED.ads_details_json,
                fetched_at = EXCLUDED.fetched_at
            """,
            (
                domain,
                ats_name,
                careers_url,
                jsonb(jobs),
                open_count,
                ads_provider,
                ads_count,
                ads_summary,
                ads_url,
                jsonb(ads_details),
                now,
            ),
        )

    # Keep has_open_jobs/jobs_snippet updated when real jobs were found
    has_jobs_flag = open_count > 0
    conn.execute(
        """
        UPDATE batch_companies
        SET careers_url = COALESCE(NULLIF(%s, ''), careers_url),
            has_open_jobs = CASE WHEN %s = TRUE THEN TRUE ELSE has_open_jobs END,
            jobs_snippet = CASE
                WHEN %s > 0 AND %s != '' THEN 'Hiring via ' || %s
                ELSE jobs_snippet
            END,
            open_jobs_json = %s,
            open_jobs_count = %s,
            ads_active_count = %s,
            ads_summary = %s,
            ads_url = %s,
            ads_details_json = %s,
            signals_fetched_at = %s,
            updated_at = %s
        WHERE id = %s
        """,
        (
            careers_url,
            has_jobs_flag,
            open_count,
            ats_name,
            ats_name,
            jsonb(jobs),
            open_count,
            ads_count,
            ads_summary,
            ads_url,
            jsonb(ads_details),
            now,
            now,
            company_id,
        ),
    )


async def enrich_company_signals_for_batch(ctx: JobContext) -> int:
    """
    Fetches live open job listings (free public ATS JSON APIs + /careers crawl)
    and optional active ads ONLY for ICP-approved companies that have deliverable leads.
    """
    dry_run = get_effective_dry_run()
    with db_session() as conn:
        companies = [
            dict(r)
            for r in conn.execute(
                """
                SELECT DISTINCT c.id, c.domain, c.clean_company_name,
                                c.careers_url, c.has_open_jobs, c.tech_stack_json
                FROM batch_companies c
                JOIN leads l ON l.company_id = c.id
                WHERE c.batch_id = %s
                  AND c.domain_status = 'alive'
                  AND c.icp_status IN ('approved', 'manual_approved')
                  AND l.dedup_status = 'active'
                  AND l.email_status IN ('verified', 'catch_all_safe')
                ORDER BY c.id ASC
                """,
                (ctx.batch_id,),
            ).fetchall()
        ]

    if not companies:
        return 0

    sem = asyncio.Semaphore(10)
    processed = 0
    cache_hits = 0

    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=httpx.Timeout(8.0),
        headers={"User-Agent": _USER_AGENT, "Accept-Language": "en-US,en;q=0.9,pt-BR;q=0.8"},
        verify=False,
    ) as client:

        async def _worker(comp: dict[str, Any]) -> None:
            nonlocal processed, cache_hits
            if ctx.is_cancelled:
                return
            async with sem:
                if ctx.is_cancelled:
                    return
                domain = str(comp["domain"])
                comp_id = int(comp["id"])
                techs = ensure_json(comp.get("tech_stack_json"), [])
                careers_url = str(comp.get("careers_url") or "")
                has_open = bool(comp.get("has_open_jobs"))

                try:
                    if not dry_run:
                        with db_session() as conn:
                            cached = conn.execute(
                                "SELECT * FROM company_signals_cache WHERE domain = %s",
                                (domain,),
                            ).fetchone()
                            if cached and _is_cache_fresh(cached["fetched_at"], settings.signals_cache_ttl_days):
                                _persist_company_signals(conn, comp_id, domain, dict(cached), save_cache=False)
                                cache_hits += 1
                                processed += 1
                                return

                    if dry_run:
                        data = _simulate_company_signals(
                            domain, comp.get("clean_company_name") or domain, careers_url, has_open, techs
                        )
                        await asyncio.sleep(0.01)
                    else:
                        ats_name, eff_careers, jobs = await _fetch_careers_and_jobs(
                            client, domain, careers_url
                        )
                        ads_info = await _fetch_searchapi_ads(client, domain)
                        if not ads_info:
                            ads_info = await _fetch_meta_ad_library(
                                client, domain, comp.get("clean_company_name") or ""
                            )
                        data = {
                            "ats_name": ats_name,
                            "careers_url": eff_careers,
                            "open_jobs_json": jobs,
                            "open_jobs_count": len(jobs),
                            "ads_provider": ads_info.get("provider", ""),
                            "active_ads_count": int(ads_info.get("active_ads_count") or 0),
                            "ads_summary": ads_info.get("summary", ""),
                            "ads_url": ads_info.get("ads_url", ""),
                            "ads_details_json": ads_info,
                        }

                    with db_session() as conn:
                        _persist_company_signals(conn, comp_id, domain, data, save_cache=True)
                    processed += 1
                except Exception:
                    pass

        await asyncio.gather(*(_worker(c) for c in companies))

    if cache_hits:
        await ctx.log(f"Reused deep signals for {cache_hits} companies from 7-day cache.")
    return processed
