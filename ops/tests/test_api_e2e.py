import time
from pathlib import Path

from fastapi.testclient import TestClient

from app import config, main
from app.db import init_db, set_effective_dry_run


def _wait_for_job(client: TestClient, batch_id: int, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(f"/api/batches/{batch_id}").json()
        if not data["is_running"]:
            return data
        time.sleep(0.05)
    raise AssertionError(f"Job for batch {batch_id} did not finish within {timeout}s")


def test_full_pipeline_e2e_dry_run(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(config.settings, "output_dir", str(tmp_path / "output"))
    monkeypatch.setattr(config.settings, "dry_run", True)
    set_effective_dry_run(True)

    with TestClient(main.app) as client:
        # Healthz & API health & UI root
        assert client.get("/healthz").status_code == 200
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["dry_run"] is True
        assert h.json()["integrations"]["database"]["engine"] == "postgresql"
        assert client.get("/").status_code == 200

        # Create retainer client
        cl_resp = client.post(
            "/api/clients",
            json={
                "name": "Acme Retainer",
                "dedup_company_mode": "exclude_company",
                "company_cooldown_days": 0,
                "signal_language": "en",
                "signal_keywords": "Account Executive, RevOps",
            },
        )
        assert cl_resp.status_code == 201
        client_id = cl_resp.json()["id"]

        # Create batch Week 1 linked to client
        b_resp = client.post(
            "/api/batches",
            json={
                "name": "E2E Week 1",
                "client_id": client_id,
                "target_count": 15,
                "max_per_domain": 2,
                "verify_buffer": 2,
                "icp_prompt": "B2B SaaS and digital agencies mid-market",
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
        assert after_dom["stats"]["domains_dead"] >= 2

        # Step 3a: ICP sample
        assert client.post(f"/api/batches/{batch_id}/run/icp_sample").status_code == 200
        after_sample = _wait_for_job(client, batch_id)
        assert after_sample["stats"]["sample_count"] > 0

        comps = client.get(f"/api/batches/{batch_id}/companies?sample_only=true").json()
        assert len(comps) > 0
        ov = client.patch(f"/api/companies/{comps[0]['id']}", json={"icp_status": "manual_approved"})
        assert ov.status_code == 200

        # Step 3b: ICP remaining
        assert client.post(f"/api/batches/{batch_id}/run/icp_all").status_code == 200
        after_icp = _wait_for_job(client, batch_id)
        assert after_icp["stats"]["icp_pending"] == 0
        assert after_icp["stats"]["icp_approved"] > 0

        # Step 4: Verify emails (with BounceBan ON)
        assert client.post(f"/api/batches/{batch_id}/run/verify_emails").status_code == 200
        after_ev = _wait_for_job(client, batch_id)
        assert (after_ev["stats"]["emails_verified"] + after_ev["stats"]["emails_catch_all_safe"]) > 0

        # Step 5: Deep signals & allocate
        assert client.post(f"/api/batches/{batch_id}/run/allocate_signals").status_code == 200
        after_alloc = _wait_for_job(client, batch_id)
        assert after_alloc["stats"]["delivered"] > 0
        assert after_alloc["stats"]["delivered"] <= 15

        # Exports include new Signal Category & Signal URL columns
        csv_resp = client.get(f"/api/batches/{batch_id}/export/csv?scope=delivered")
        assert csv_resp.status_code == 200
        assert "Contact Name,First Name,Last Name,Email" in csv_resp.text
        assert "Signal Category,Signal URL" in csv_resp.text

        pack_resp = client.post(f"/api/batches/{batch_id}/export/save-pack")
        assert pack_resp.status_code == 200
        pack = pack_resp.json()
        assert len(pack["files"]) == 3
        for f in pack["files"]:
            assert (Path(pack["folder_path"]) / f["filename"]).is_file()

        # Verify delivered leads respect max_per_domain=2 and include available_signals
        delivered_leads = client.get(f"/api/batches/{batch_id}/leads?delivery_status=delivered").json()
        counts: dict[str, int] = {}
        for lead in delivered_leads:
            assert lead["buying_signal"] != ""
            assert isinstance(lead["available_signals"], list)
            assert len(lead["available_signals"]) >= 1
            counts[lead["domain"]] = counts.get(lead["domain"], 0) + 1
        assert all(c <= 2 for c in counts.values())

        # Week 2 batch for SAME client skips previously delivered leads/companies at ingest!
        b2_resp = client.post(
            "/api/batches",
            json={"name": "E2E Week 2", "client_id": client_id, "target_count": 15},
        )
        assert b2_resp.status_code == 201
        b2_id = b2_resp.json()["id"]
        s2_resp = client.post(f"/api/batches/{b2_id}/load-sample")
        assert s2_resp.status_code == 200
        assert s2_resp.json()["ingest"]["skipped_client_leads"] > 0
        assert s2_resp.json()["ingest"]["skipped_client_companies"] > 0

        # Step 6: Bounce replacement
        bounced_email = delivered_leads[0]["email"]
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
