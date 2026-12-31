from pathlib import Path

from app.db import db_session, init_db
from app.pipeline.ingest import compute_seniority_rank, ingest_apollo_csv

SAMPLE_CSV = """First Name,Last Name,Title,Company,Email,Website,Person Linkedin Url,Industry,Seniority
MARCUS,CHEN 🚀,VP OF SALES,STACKRELAY INC.,m.chen@stackrelay.io,https://www.stackrelay.io,https://linkedin.com/in/mchen-sales,Software,vp
Marcus,Chen,VP Sales,StackRelay Inc.,m.chen@stackrelay.io,https://stackrelay.io,https://linkedin.com/in/mchen-sales,Software,vp
Marcus,Chen,VP Sales,StackRelay Inc.,m.alt@stackrelay.io,https://stackrelay.io,https://linkedin.com/in/mchen-sales,Software,vp
Marcus,Chen,VP Sales,StackRelay Inc.,m.third@stackrelay.io,https://stackrelay.io,https://linkedin.com/in/mchen-other,Software,vp
Lucas,Mendes,CEO,StackRelay Inc.,lucas@stackrelay.io,https://stackrelay.io,https://linkedin.com/in/lucas-mendes,Software,c_suite
Ana,Souza,Manager,StackRelay Inc.,ana@stackrelay.io,https://stackrelay.io,https://linkedin.com/in/ana-souza,Software,manager
"""


def test_ingest_dedup_and_seniority(tmp_path: Path):
    db_file = tmp_path / "test.db"
    init_db(db_file)

    with db_session(db_file) as conn:
        cur = conn.execute(
            """
            INSERT INTO batches (name, target_count, target_titles_json, max_per_domain, created_at, updated_at)
            VALUES ('Test Batch', 100, '["VP of Sales"]', 2, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')
            """
        )
        batch_id = int(cur.lastrowid)
        stats = ingest_apollo_csv(conn, batch_id, SAMPLE_CSV)

        assert stats["rows_read"] == 6
        assert stats["inserted_active"] == 3
        assert stats["duplicates_email"] == 1
        assert stats["duplicates_linkedin"] == 1
        assert stats["duplicates_person"] == 1
        assert stats["companies_created"] == 1

        # Re-uploading same CSV deduplicates all rows safely
        stats2 = ingest_apollo_csv(conn, batch_id, SAMPLE_CSV)
        assert stats2["inserted_active"] == 0
        assert stats2["companies_created"] == 0


def test_seniority_rank_orders_target_titles_higher():
    vp_target = compute_seniority_rank("VP of Sales", "vp", ["VP of Sales"])
    mgr = compute_seniority_rank("Sales Manager", "manager", ["VP of Sales"])
    assert vp_target < mgr
