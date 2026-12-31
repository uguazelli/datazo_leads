from app.db import db_session, jsonb, utc_now
from app.pipeline.export import CSV_HEADERS, build_csv
from app.pipeline.signal_fetchers import (
    _persist_company_signals,
    detect_ats_from_url,
    parse_ashby_payload,
    parse_breezy_payload,
    parse_greenhouse_payload,
    parse_gupy_html,
    parse_json_ld_jobs,
    parse_lever_payload,
    parse_smartrecruiters_payload,
    parse_workable_payload,
)
from app.pipeline.signals import build_signal_candidates_for_lead, enrich_signals_for_batch


def test_ats_url_detection_and_parsers():
    assert detect_ats_from_url("https://boards.greenhouse.io/acme/jobs/123") == ("Greenhouse", "acme")
    assert detect_ats_from_url("https://jobs.lever.co/stripe") == ("Lever", "stripe")
    assert detect_ats_from_url("https://jobs.ashbyhq.com/linear") == ("Ashby", "linear")
    assert detect_ats_from_url("https://apply.workable.com/notion/") == ("Workable", "notion")
    assert detect_ats_from_url("https://jobs.smartrecruiters.com/Visa") == ("SmartRecruiters", "visa")
    assert detect_ats_from_url("https://acme.breezy.hr") == ("Breezy HR", "acme")
    assert detect_ats_from_url("https://empresa.gupy.io") == ("Gupy", "empresa")

    gh = parse_greenhouse_payload(
        {"jobs": [{"title": "Senior Account Executive", "departments": [{"name": "Sales"}], "location": {"name": "Remote"}, "absolute_url": "https://boards.greenhouse.io/acme/jobs/1", "updated_at": "2026-12-20"}]},
        "acme",
    )
    assert gh[0]["title"] == "Senior Account Executive" and gh[0]["ats"] == "Greenhouse"

    lv = parse_lever_payload(
        [{"text": "RevOps Manager", "categories": {"team": "Operations", "location": "Austin"}, "hostedUrl": "https://jobs.lever.co/acme/1", "createdAt": 1735000000000}],
        "acme",
    )
    assert lv[0]["title"] == "RevOps Manager" and lv[0]["ats"] == "Lever"

    ab = parse_ashby_payload(
        {"jobs": [{"title": "Demand Gen Lead", "department": "Marketing", "location": "US", "jobUrl": "https://jobs.ashbyhq.com/acme/1", "publishedAt": "2026-12-10"}]},
        "acme",
    )
    assert ab[0]["title"] == "Demand Gen Lead" and ab[0]["ats"] == "Ashby"

    wk = parse_workable_payload(
        {"jobs": [{"title": "SDR Outbound", "department": "Sales", "city": "SP", "country": "BR", "url": "https://apply.workable.com/acme/j/1", "published_on": "2026-12-15"}]},
        "acme",
    )
    assert wk[0]["title"] == "SDR Outbound" and wk[0]["ats"] == "Workable"

    sr = parse_smartrecruiters_payload(
        {"content": [{"id": "99", "name": "Cloud Architect", "department": {"label": "Eng"}, "location": {"city": "NYC", "country": "US"}, "releasedDate": "2026-12-18"}]},
        "acme",
    )
    assert sr[0]["title"] == "Cloud Architect" and "smartrecruiters.com/acme/99" in sr[0]["url"]

    bz = parse_breezy_payload(
        [{"name": "Paid Media Manager", "department": "Growth", "location": {"name": "Remote"}, "url": "https://acme.breezy.hr/p/1", "published_date": "2026-12-01"}],
        "acme",
    )
    assert bz[0]["title"] == "Paid Media Manager" and bz[0]["ats"] == "Breezy HR"

    gupy_html = '<html><body><a href="/jobs/12345">Executivo de Contas Sênior</a></body></html>'
    gp = parse_gupy_html(gupy_html, "https://empresa.gupy.io")
    assert gp[0]["title"] == "Executivo de Contas Sênior" and gp[0]["ats"] == "Gupy"

    ld_html = '<script type="application/ld+json">{"@type":"JobPosting","title":"Staff Data Engineer","url":"/careers/data","datePosted":"2026-12-22"}</script>'
    ld = parse_json_ld_jobs(ld_html, "https://acme.io/careers")
    assert ld[0]["title"] == "Staff Data Engineer" and ld[0]["url"] == "https://acme.io/careers/data"


def test_signal_ranking_bilingual_and_priority_ladder():
    lead = {
        "clean_title": "VP of Sales",
        "domain": "acme.io",
        "linkedin_url": "https://linkedin.com/in/vp",
        "industry": "SaaS",
        "extra_json": {
            "job_change": "Promoted 2 months ago",
            "stage": "Series A",
            "funding_amount": "$12M",
            "funding_date": "2026-11-01",
        },
    }
    company = {
        "domain": "acme.io",
        "open_jobs_json": [
            {"title": "Office Manager", "department": "Admin", "url": "https://boards.greenhouse.io/acme/1", "ats": "Greenhouse", "posted_at": "2026-12-01"},
            {"title": "Senior Account Executive", "department": "Sales", "url": "https://boards.greenhouse.io/acme/2", "ats": "Greenhouse", "posted_at": "2026-12-20"},
            {"title": "SDR Outbound", "department": "Sales", "url": "https://boards.greenhouse.io/acme/3", "ats": "Greenhouse", "posted_at": "2026-12-21"},
        ],
        "open_jobs_count": 3,
        "has_open_jobs": True,
        "careers_url": "https://boards.greenhouse.io/acme",
        "ads_active_count": 14,
        "ads_summary": "Search & Display",
        "ads_url": "https://adstransparency.google.com/?domain=acme.io",
        "ads_details_json": {"provider": "Google Ads"},
        "website_hook": "Launched self-serve AI workflow builder",
        "tech_stack_json": ["HubSpot", "Meta Pixel", "Google Ads"],
        "business_summary": "Acme builds B2B workflow software.",
    }

    cands_en = build_signal_candidates_for_lead(lead, company, signal_language="en", client_keywords="Account Executive")
    cats = [c["category"] for c in cands_en]
    assert cats == [
        "hiring-specific",
        "active-ads",
        "job-change",
        "funding",
        "website-hook",
        "paid-pixels",
        "tech-ads",
        "context",
    ]
    assert "Senior Account Executive" in cands_en[0]["text"]
    assert cands_en[0]["url"] == "https://boards.greenhouse.io/acme/2"

    cands_pt = build_signal_candidates_for_lead(lead, company, signal_language="pt-br", client_keywords="Account Executive")
    assert cands_pt[0]["text"].startswith("Contratando Senior Account Executive")
    assert "anúncios ativos" in cands_pt[1]["text"]
    assert cands_pt[3]["text"].startswith("Captação:")


def test_enrich_respects_manual_override_and_exports_new_columns():
    now = utc_now()
    with db_session() as conn:
        client_id = int(
            conn.execute(
                "INSERT INTO clients (name, signal_language, signal_keywords) VALUES ('PT Client', 'pt-br', 'RevOps') RETURNING id"
            ).fetchone()["id"]
        )
        batch_id = int(
            conn.execute(
                "INSERT INTO batches (name, client_id, signal_language) VALUES ('Sig Batch', %s, 'pt-br') RETURNING id",
                (client_id,),
            ).fetchone()["id"]
        )
        comp_id = int(
            conn.execute(
                """
                INSERT INTO batch_companies (
                    batch_id, domain, clean_company_name, domain_status, icp_status, icp_score,
                    open_jobs_json, open_jobs_count, has_open_jobs, updated_at
                ) VALUES (%s, 'acme.io', 'Acme', 'alive', 'approved', 92, %s, 1, TRUE, %s)
                RETURNING id
                """,
                (
                    batch_id,
                    jsonb([{"title": "RevOps Manager", "department": "RevOps", "url": "https://jobs.lever.co/acme/1", "ats": "Lever", "posted_at": "2026-12-20"}]),
                    now,
                ),
            ).fetchone()["id"]
        )
        auto_id = int(
            conn.execute(
                """
                INSERT INTO leads (
                    batch_id, company_id, clean_full_name, email, domain,
                    dedup_status, email_status, delivery_status, signal_manual
                ) VALUES (%s, %s, 'Auto Lead', 'auto@acme.io', 'acme.io', 'active', 'verified', 'delivered', FALSE)
                RETURNING id
                """,
                (batch_id, comp_id),
            ).fetchone()["id"]
        )
        manual_id = int(
            conn.execute(
                """
                INSERT INTO leads (
                    batch_id, company_id, clean_full_name, email, domain,
                    buying_signal, signal_source, signal_category, signal_url,
                    dedup_status, email_status, delivery_status, signal_manual
                ) VALUES (%s, %s, 'Manual Lead', 'manual@acme.io', 'acme.io', 'Custom hook', 'Manual edit', 'custom', 'https://example.com/post', 'active', 'verified', 'delivered', TRUE)
                RETURNING id
                """,
                (batch_id, comp_id),
            ).fetchone()["id"]
        )

        updated = enrich_signals_for_batch(conn, batch_id)
        assert updated == 1

        auto_row = conn.execute("SELECT * FROM leads WHERE id = %s", (auto_id,)).fetchone()
        assert "RevOps Manager" in auto_row["buying_signal"]
        assert auto_row["signal_category"] == "hiring-specific"
        assert auto_row["signal_url"] == "https://jobs.lever.co/acme/1"

        manual_row = conn.execute("SELECT * FROM leads WHERE id = %s", (manual_id,)).fetchone()
        assert manual_row["buying_signal"] == "Custom hook"
        assert manual_row["signal_url"] == "https://example.com/post"

        assert CSV_HEADERS[-2:] == ["Signal Category", "Signal URL"]
        csv_text = build_csv(conn, batch_id, scope="delivered")
        assert "hiring-specific,https://jobs.lever.co/acme/1" in csv_text
        assert "custom,https://example.com/post" in csv_text


def test_company_signals_cache_roundtrip():
    with db_session() as conn:
        batch_id = int(
            conn.execute(
                "INSERT INTO batches (name) VALUES ('Cache Test') RETURNING id"
            ).fetchone()["id"]
        )
        comp_id = int(
            conn.execute(
                """
                INSERT INTO batch_companies (batch_id, domain, clean_company_name, domain_status, icp_status)
                VALUES (%s, 'cacheco.io', 'CacheCo', 'alive', 'approved')
                RETURNING id
                """,
                (batch_id,),
            ).fetchone()["id"]
        )
        _persist_company_signals(
            conn,
            comp_id,
            "cacheco.io",
            {
                "ats_name": "Ashby",
                "careers_url": "https://jobs.ashbyhq.com/cacheco",
                "open_jobs_json": [{"title": "AE", "url": "https://jobs.ashbyhq.com/cacheco/1", "ats": "Ashby"}],
                "open_jobs_count": 1,
                "ads_provider": "Google Ads",
                "active_ads_count": 8,
                "ads_summary": "Search",
                "ads_url": "https://adstransparency.google.com/?domain=cacheco.io",
                "ads_details_json": {"provider": "Google Ads"},
            },
            save_cache=True,
        )
        cached = conn.execute(
            "SELECT * FROM company_signals_cache WHERE domain = 'cacheco.io'"
        ).fetchone()
        assert cached is not None
        assert cached["ats_name"] == "Ashby"
        assert cached["open_jobs_count"] == 1
        assert cached["active_ads_count"] == 8

