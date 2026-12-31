from datetime import timedelta

from app.db import db_session, get_batch_stats, utc_now
from app.pipeline.allocate import allocate_batch_leads
from app.pipeline.client_memory import import_client_suppressions, record_delivered_leads
from app.pipeline.export import build_qa_summary_rows, build_rejected_audit_csv
from app.pipeline.ingest import ingest_apollo_csv
from app.pipeline.replace import commit_replacements, preview_replacements

CSV_TWO_COS = """First Name,Last Name,Title,Company,Email,Website,Person Linkedin Url,Industry
Alice,Smith,CEO,Alpha Corp,alice@alpha.io,https://alpha.io,https://linkedin.com/in/alice-smith,SaaS
Aaron,Jones,VP Sales,Alpha Corp,aaron@alpha.io,https://alpha.io,https://linkedin.com/in/aaron-jones,SaaS
Bob,White,CEO,Beta Corp,bob@beta.io,https://beta.io,https://linkedin.com/in/bob-white,SaaS
"""


def _create_client(conn, name: str, mode: str = "exclude_company", cooldown: int = 0) -> int:
    return int(
        conn.execute(
            """
            INSERT INTO clients (name, dedup_company_mode, company_cooldown_days)
            VALUES (%s, %s, %s)
            RETURNING id
            """,
            (name, mode, cooldown),
        ).fetchone()["id"]
    )


def _create_batch(conn, name: str, client_id: int | None, target: int = 10, max_per_domain: int = 2) -> int:
    return int(
        conn.execute(
            """
            INSERT INTO batches (name, client_id, target_count, max_per_domain)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (name, client_id, target, max_per_domain),
        ).fetchone()["id"]
    )


def _mark_ready(conn, batch_id: int, domain: str, icp_score: int = 90) -> None:
    conn.execute(
        """
        UPDATE batch_companies
        SET domain_status = 'alive', icp_status = 'approved', icp_score = %s
        WHERE batch_id = %s AND domain = %s
        """,
        (icp_score, batch_id, domain),
    )
    conn.execute(
        """
        UPDATE leads
        SET email_status = 'verified'
        WHERE batch_id = %s AND domain = %s AND dedup_status = 'active'
        """,
        (batch_id, domain),
    )


def test_exclude_company_and_client_isolation_and_delete_survival():
    with db_session() as conn:
        cl_a = _create_client(conn, "Client A", mode="exclude_company", cooldown=0)
        cl_b = _create_client(conn, "Client B", mode="exclude_company", cooldown=0)

        w1 = _create_batch(conn, "A Week 1", cl_a, target=1, max_per_domain=1)
        ingest_apollo_csv(conn, w1, CSV_TWO_COS)
        _mark_ready(conn, w1, "alpha.io", 95)
        _mark_ready(conn, w1, "beta.io", 80)
        alloc = allocate_batch_leads(conn, w1)
        assert alloc["delivered_total"] == 1
        assert alloc["reserve_total"] == 2  # aaron@alpha.io + bob@beta.io stay in reserve

        # Deleting Week 1 must keep alpha.io & alice@alpha.io in client_delivered_history
        record_delivered_leads(conn, w1)
        conn.execute("DELETE FROM batches WHERE id = %s", (w1,))

        # Week 2 for Client A: BOTH alice@alpha.io AND colleague aaron@alpha.io are blocked;
        # bob@beta.io (which was only in reserve) MUST still be eligible!
        w2 = _create_batch(conn, "A Week 2", cl_a, target=10, max_per_domain=2)
        ing = ingest_apollo_csv(conn, w2, CSV_TWO_COS)
        assert ing["skipped_client_leads"] == 2
        assert ing["skipped_client_companies"] == 1
        assert ing["inserted_active"] == 1

        alpha_comp = conn.execute(
            "SELECT domain_status, fail_reason FROM batch_companies WHERE batch_id = %s AND domain = 'alpha.io'",
            (w2,),
        ).fetchone()
        assert alpha_comp["domain_status"] == "skipped_client"
        assert "A Week 1" in alpha_comp["fail_reason"]

        stats = get_batch_stats(conn, w2)
        assert stats["client_history_skipped"] == 2
        assert stats["client_companies_skipped"] == 1
        assert stats["domains_dead"] == 0

        # QA Summary & Rejected Audit CSV include client memory skip reasons
        _, summary_text = build_qa_summary_rows(conn, w2)
        assert "Previously delivered to client skipped: 2" in summary_text
        audit_csv, _ = build_rejected_audit_csv(conn, w2)
        assert "Client memory" in audit_csv
        assert "A Week 1" in audit_csv

        # Client B is completely unaffected!
        b_w1 = _create_batch(conn, "B Week 1", cl_b, target=10, max_per_domain=2)
        ing_b = ingest_apollo_csv(conn, b_w1, CSV_TWO_COS)
        assert ing_b["skipped_client_leads"] == 0
        assert ing_b["inserted_active"] == 3


def test_cumulative_cap_and_person_only_and_cooldown():
    with db_session() as conn:
        # 1. cumulative_cap: max_per_domain=2, deliver 1 in W1 -> only 1 new contact allowed in W2
        cl_cap = _create_client(conn, "Cap Client", mode="cumulative_cap", cooldown=0)
        w1 = _create_batch(conn, "Cap W1", cl_cap, target=1, max_per_domain=2)
        ingest_apollo_csv(conn, w1, CSV_TWO_COS)
        _mark_ready(conn, w1, "alpha.io", 95)
        allocate_batch_leads(conn, w1)

        csv_three_alpha = """First Name,Last Name,Title,Company,Email,Website,Person Linkedin Url
Alice,Smith,CEO,Alpha Corp,alice@alpha.io,https://alpha.io,https://linkedin.com/in/alice-smith
Aaron,Jones,VP Sales,Alpha Corp,aaron@alpha.io,https://alpha.io,https://linkedin.com/in/aaron-jones
Amber,Lee,CRO,Alpha Corp,amber@alpha.io,https://alpha.io,https://linkedin.com/in/amber-lee
"""
        w2 = _create_batch(conn, "Cap W2", cl_cap, target=10, max_per_domain=2)
        ingest_apollo_csv(conn, w2, csv_three_alpha)
        _mark_ready(conn, w2, "alpha.io", 95)
        res_w2 = allocate_batch_leads(conn, w2)
        # alice skipped at ingest; aaron delivered (total 2/2 cumulative); amber goes to reserve
        assert res_w2["delivered_total"] == 1
        assert res_w2["reserve_total"] == 1

        # 2. person_only: blocks delivered person, allows colleagues
        cl_po = _create_client(conn, "PersonOnly Client", mode="person_only", cooldown=0)
        p1 = _create_batch(conn, "PO W1", cl_po, target=1, max_per_domain=1)
        ingest_apollo_csv(conn, p1, CSV_TWO_COS)
        _mark_ready(conn, p1, "alpha.io", 95)
        allocate_batch_leads(conn, p1)

        p2 = _create_batch(conn, "PO W2", cl_po, target=10, max_per_domain=2)
        ing_p2 = ingest_apollo_csv(conn, p2, CSV_TWO_COS)
        assert ing_p2["skipped_client_leads"] == 1  # only alice blocked
        assert ing_p2["inserted_active"] == 2  # aaron + bob allowed

        # 3. cooldown_days = 90: 100-day-old delivery releases company; 30-day-old blocks
        cl_cd = _create_client(conn, "Cooldown Client", mode="exclude_company", cooldown=90)
        old_dt = utc_now() - timedelta(days=100)
        recent_dt = utc_now() - timedelta(days=30)
        conn.execute(
            """
            INSERT INTO client_delivered_history (client_id, email, domain, source_batch_name, entry_type, delivered_at)
            VALUES (%s, 'old@alpha.io', 'alpha.io', 'Old Batch', 'delivery', %s),
                   (%s, 'rec@beta.io', 'beta.io', 'Recent Batch', 'delivery', %s)
            """,
            (cl_cd, old_dt, cl_cd, recent_dt),
        )
        cd_batch = _create_batch(conn, "CD W2", cl_cd, target=10, max_per_domain=2)
        ing_cd = ingest_apollo_csv(conn, cd_batch, CSV_TWO_COS)
        # alpha.io eligible (2 contacts), beta.io blocked (1 contact)
        assert ing_cd["inserted_active"] == 2
        assert ing_cd["skipped_client_leads"] == 1


def test_manual_suppressions_and_concurrent_double_guard_and_replace():
    with db_session() as conn:
        cl = _create_client(conn, "Suppress Client", mode="exclude_company", cooldown=0)
        imp = import_client_suppressions(conn, cl, "bob@beta.io\nalpha.io", source_label="Legacy CSV")
        assert imp["emails_added"] == 1
        assert imp["domains_added"] == 1

        b = _create_batch(conn, "After Suppress", cl, target=10, max_per_domain=2)
        ing = ingest_apollo_csv(conn, b, CSV_TWO_COS)
        assert ing["skipped_client_leads"] == 3
        assert ing["inserted_active"] == 0

        # Concurrent batch double-guard in allocate & replace
        cl2 = _create_client(conn, "Race Client", mode="exclude_company", cooldown=0)
        batch_x = _create_batch(conn, "Race X", cl2, target=1, max_per_domain=2)
        batch_y = _create_batch(conn, "Race Y", cl2, target=10, max_per_domain=2)

        # Ingest BOTH before either is allocated (both think alpha.io is free)
        ingest_apollo_csv(conn, batch_x, CSV_TWO_COS)
        ingest_apollo_csv(conn, batch_y, CSV_TWO_COS)
        _mark_ready(conn, batch_x, "alpha.io", 95)
        _mark_ready(conn, batch_y, "alpha.io", 95)
        _mark_ready(conn, batch_y, "beta.io", 85)

        # Deliver batch_x first (alpha.io delivered)
        res_x = allocate_batch_leads(conn, batch_x)
        assert res_x["delivered_total"] == 1

        # Allocating batch_y now catches alpha.io via double-guard and only delivers beta.io!
        res_y = allocate_batch_leads(conn, batch_y)
        assert res_y["client_skipped"] == 2
        assert res_y["delivered_total"] == 1

        # Also test replace.py skips reserve lead that was delivered in another batch
        batch_z = _create_batch(conn, "Race Z", cl2, target=1, max_per_domain=1)
        ingest_apollo_csv(conn, batch_z, """First Name,Last Name,Title,Company,Email,Website
Cara,Zed,CEO,Gamma,cara@gamma.io,https://gamma.io
Bob,White,CEO,Beta Corp,bob@beta.io,https://beta.io
""")
        _mark_ready(conn, batch_z, "gamma.io", 95)
        _mark_ready(conn, batch_z, "beta.io", 80)
        # Note: batch_y already delivered bob@beta.io, so allocate/replace must NOT pick bob
        preview = preview_replacements(conn, batch_y, ["bob@beta.io"])
        assert preview["matched_count"] == 1
        assert preview["replacements_available"] == 0
        # Test commit on batch_x replacing alice@alpha.io with aaron@alpha.io (same batch)
        prev_x = preview_replacements(conn, batch_x, ["alice@alpha.io"])
        assert prev_x["matched_count"] == 1
        com_x = commit_replacements(conn, batch_x, ["alice@alpha.io"])
        assert com_x["committed"] is True
