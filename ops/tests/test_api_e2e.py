import time
from pathlib import Path

from fastapi.testclient import TestClient

from app import config, main
from app.db import init_db, set_effective_dry_run


def _wait_for_job(client: TestClient, batch_id: int, timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(f"/api/batches/{batch_id}").json()
        if not data["is_running"]:
            return data
        time.sleep(0.05)
    raise AssertionError(f"Job for batch {batch_id} did not finish within {timeout}s")


def test_full_pipeline_e2e_dry_run(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(config.settings, "data_dir", str(tmp_path))
    monkeypatch.setattr(config.settings, "output_dir", str(tmp_path / "output"))
    monkeypatch.setattr(config.settings, "dry_run", True)
    init_db()
    set_effective_dry_run(True)

    with TestClient(main.app) as client:
        # Health & UI root
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["dry_run"] is True
        assert client.get("/").status_code == 200

        # Create batch
        b_resp = client.post(
            "/api/batches",
            json={
                "name": "E2E Test Batch",
                "target_count": 15,
                "max_per_domain": 2,
                "verify_buffer": 2,
                "icp_prompt": "B2B SaaS e agências digitais de médio porte",
                "negative_icp": "bakery, hospital",
                "target_titles": ["CEO", "Founder", "VP of Sales"],
                "use_bounceban": True,
            },
        )
        assert b_resp.status_code == 201
        batch_id = b_resp.json()["id"]

        # Load built-in sample Apollo CSV
        s_resp = client.post(f"/api/batches/{batch_id}/load-sample")
        assert s_resp.status_code == 200
        assert s_resp.json()["ingest"]["rows_read"] == 60
        assert s_resp.json()["ingest"]["duplicates_email"] >= 1

        # Step 2: Check domains
        assert client.post(f"/api/batches/{batch_id}/run/domains").status_code == 200
        after_dom = _wait_for_job(client, batch_id)
        assert after_dom["stats"]["domains_alive"] > 0
        assert after_dom["stats"]["domains_dead"] >= 2  # dead + parked in sample CSV

        # Step 3a: ICP sample
        assert client.post(f"/api/batches/{batch_id}/run/icp_sample").status_code == 200
        after_sample = _wait_for_job(client, batch_id)
        assert after_sample["stats"]["sample_count"] > 0

        # Manual override on first company
        comps = client.get(f"/api/batches/{batch_id}/companies?sample_only=true").json()
        assert len(comps) > 0
        ov = client.patch(f"/api/companies/{comps[0]['id']}", json={"icp_status": "manual_approved"})
        assert ov.status_code == 200

        # Step 3b: ICP remaining
        assert client.post(f"/api/batches/{batch_id}/run/icp_all").status_code == 200
        after_icp = _wait_for_job(client, batch_id)
        assert after_icp["stats"]["icp_pending"] == 0
        assert after_icp["stats"]["icp_approved"] > 0

        # Steps 6+7: Verify emails (with BounceBan ON)
        assert client.post(f"/api/batches/{batch_id}/run/verify_emails").status_code == 200
        after_ev = _wait_for_job(client, batch_id)
        assert (after_ev["stats"]["emails_verified"] + after_ev["stats"]["emails_catch_all_safe"]) > 0

        # Steps 5b+8: Signals & allocate
        assert client.post(f"/api/batches/{batch_id}/run/allocate_signals").status_code == 200
        after_alloc = _wait_for_job(client, batch_id)
        assert after_alloc["stats"]["delivered"] > 0
        assert after_alloc["stats"]["delivered"] <= 15

        # Step 9: CSV download + Save CSV to output/ + Webhook dry-run + Sheets dry-run
        csv_resp = client.get(f"/api/batches/{batch_id}/export/csv?scope=delivered")
        assert csv_resp.status_code == 200
        assert "Contact Name,First Name,Last Name,Email" in csv_resp.text
        assert "Buying Signal" in csv_resp.text

        save_resp = client.post(f"/api/batches/{batch_id}/export/save-csv?scope=delivered")
        assert save_resp.status_code == 200
        saved = save_resp.json()
        assert saved["rows_written"] == after_alloc["stats"]["delivered"]
        assert (tmp_path / "output" / saved["filename"]).is_file()

        pack_resp = client.post(f"/api/batches/{batch_id}/export/save-pack")
        assert pack_resp.status_code == 200
        pack = pack_resp.json()
        assert len(pack["files"]) == 3
        pack_dir = Path(pack["folder_path"])
        for f in pack["files"]:
            assert (pack_dir / f["filename"]).is_file()
        assert "Lead List QA Summary" in pack["summary_text"]

        qa_csv = client.get(f"/api/batches/{batch_id}/export/csv?scope=qa_summary")
        assert qa_csv.status_code == 200
        assert "Metric,Value,Notes" in qa_csv.text

        rej_csv = client.get(f"/api/batches/{batch_id}/export/csv?scope=rejected_audit")
        assert rej_csv.status_code == 200
        assert "Record Type,Company,Domain,Contact Name,Email,Stage,Status,Reason" in rej_csv.text

        wh_resp = client.post(
            f"/api/batches/{batch_id}/export/webhook",
            json={"webhook_url": "https://example.com/hook"},
        )
        assert wh_resp.status_code == 200
        assert wh_resp.json()["dry_run"] is True

        sh_resp = client.post(
            f"/api/batches/{batch_id}/export/sheets",
            json={"sheet_url": "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz123456/edit"},
        )
        assert sh_resp.status_code == 200
        assert sh_resp.json()["dry_run"] is True

        # Verify delivered leads respect max_per_domain=2 and have buying_signal
        delivered_leads = client.get(f"/api/batches/{batch_id}/leads?delivery_status=delivered").json()
        counts: dict[str, int] = {}
        for lead in delivered_leads:
            assert lead["buying_signal"] != ""
            counts[lead["domain"]] = counts.get(lead["domain"], 0) + 1
        assert all(c <= 2 for c in counts.values())

        # Step 10: Bounce replacement
        bounced_email = delivered_leads[0]["email"]
        prev = client.post(
            f"/api/batches/{batch_id}/replace/preview",
            json={"raw_text": bounced_email},
        )
        assert prev.status_code == 200
        assert prev.json()["matched_count"] == 1

        com = client.post(
            f"/api/batches/{batch_id}/replace/commit",
            json={"raw_text": bounced_email, "sync_sheets": False},
        )
        assert com.status_code == 200
        assert com.json()["stats"]["bounced"] == 1
        assert com.json()["stats"]["replacements_done"] == 1

        # Persistence check: re-init db does not wipe data
        init_db()
        persisted = client.get(f"/api/batches/{batch_id}").json()
        assert persisted["stats"]["bounced"] == 1
