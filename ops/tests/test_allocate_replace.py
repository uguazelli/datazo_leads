from app.db import db_session, get_batch_stats, utc_now
from app.pipeline.allocate import allocate_batch_leads
from app.pipeline.replace import commit_replacements, parse_bounced_emails, preview_replacements


def _seed_batch_with_leads(conn, target_count: int = 3, max_per_domain: int = 2) -> int:
    now = utc_now()
    batch_id = int(
        conn.execute(
            """
            INSERT INTO batches (name, target_count, max_per_domain, created_at, updated_at)
            VALUES ('Alloc Test', %s, %s, %s, %s)
            RETURNING id
            """,
            (target_count, max_per_domain, now, now),
        ).fetchone()["id"]
    )

    ca = int(
        conn.execute(
            """
            INSERT INTO batch_companies (batch_id, domain, clean_company_name, domain_status, icp_status, icp_score, updated_at)
            VALUES (%s, 'compa.io', 'CompA', 'alive', 'approved', 95, %s)
            RETURNING id
            """,
            (batch_id, now),
        ).fetchone()["id"]
    )
    cb = int(
        conn.execute(
            """
            INSERT INTO batch_companies (batch_id, domain, clean_company_name, domain_status, icp_status, icp_score, updated_at)
            VALUES (%s, 'compb.io', 'CompB', 'alive', 'approved', 85, %s)
            RETURNING id
            """,
            (batch_id, now),
        ).fetchone()["id"]
    )
    cc = int(
        conn.execute(
            """
            INSERT INTO batch_companies (batch_id, domain, clean_company_name, domain_status, icp_status, icp_score, updated_at)
            VALUES (%s, 'compc.io', 'CompC', 'alive', 'approved', 80, %s)
            RETURNING id
            """,
            (batch_id, now),
        ).fetchone()["id"]
    )

    leads = [
        (ca, "Alice", "a1@compa.io", "compa.io", 10, "verified"),
        (ca, "Aaron", "a2@compa.io", "compa.io", 20, "verified"),
        (ca, "Amber", "a3@compa.io", "compa.io", 30, "verified"),
        (cb, "Bob", "b1@compb.io", "compb.io", 15, "verified"),
        (cb, "Betty", "b2@compb.io", "compb.io", 25, "catch_all_safe"),
        (cc, "Carl", "c1@compc.io", "compc.io", 10, "invalid"),
    ]
    for cid, name, email, dom, rank, est in leads:
        conn.execute(
            """
            INSERT INTO leads (
                batch_id, company_id, clean_full_name, clean_first_name, clean_company,
                email, domain, seniority_rank, dedup_status, email_status, delivery_status,
                created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'active', %s, 'candidate', %s, %s)
            """,
            (batch_id, cid, name, name, dom.split(".")[0], email, dom, rank, est, now, now),
        )
    return batch_id


def test_allocate_domain_cap_and_reserve_and_replace():
    with db_session() as conn:
        batch_id = _seed_batch_with_leads(conn, target_count=3, max_per_domain=2)
        res = allocate_batch_leads(conn, batch_id)
        assert res["delivered_total"] == 3
        assert res["reserve_total"] == 2

        delivered = {
            r["email"]
            for r in conn.execute(
                "SELECT email FROM leads WHERE batch_id = %s AND delivery_status = 'delivered'",
                (batch_id,),
            ).fetchall()
        }
        assert delivered == {"a1@compa.io", "a2@compa.io", "b1@compb.io"}

        bounced = parse_bounced_emails("Hard bounce detected:\nA1@COMPA.IO\nunknown@nowhere.com")
        assert bounced == ["a1@compa.io", "unknown@nowhere.com"]

        preview = preview_replacements(conn, batch_id, bounced)
        assert preview["matched_count"] == 1
        assert preview["replacements_available"] == 1
        assert preview["unmatched_emails"] == ["unknown@nowhere.com"]
        assert preview["pairs"][0]["replacement_email"] == "a3@compa.io"

        committed = commit_replacements(conn, batch_id, bounced, sync_sheets=False, dry_run=True)
        assert committed["committed"] is True

        stats = get_batch_stats(conn, batch_id)
        assert stats["delivered"] == 3
        assert stats["bounced"] == 1
        assert stats["reserve"] == 1

        dom_counts = conn.execute(
            """
            SELECT domain, COUNT(*) AS cnt FROM leads
            WHERE batch_id = %s AND delivery_status = 'delivered'
            GROUP BY domain
            """,
            (batch_id,),
        ).fetchall()
        assert all(int(r["cnt"]) <= 2 for r in dom_counts)

        cache_row = conn.execute(
            "SELECT hard_bounced FROM email_cache WHERE email = 'a1@compa.io'"
        ).fetchone()
        assert cache_row is not None and bool(cache_row["hard_bounced"]) is True
