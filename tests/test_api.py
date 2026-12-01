from pathlib import Path

from fastapi.testclient import TestClient

from regpulse.api.app import create_app
from regpulse.config import Settings


def test_api_routes_and_mock_portals(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "regpulse.db",
        llm_provider="heuristic",
        alert_dry_run=True,
    )
    settings.ensure_dirs()
    app = create_app(settings)
    client = TestClient(app)

    assert client.get("/api/health").json()["status"] == "ok"
    assert "RegPulse India" in client.get("/").text

    # Seed buyers & check MRR calculation
    seeded = client.post("/api/demo/seed-subscribers").json()
    assert len(seeded) == 3
    metrics = client.get("/api/metrics").json()
    assert metrics["active_subscribers"] == 3
    assert metrics["mrr_inr"] == 9500  # 3500 + 4000 + 2000

    # Verify RSS endpoint returns valid XML
    rss = client.get("/api/feed.xml")
    assert rss.status_code == 200
    assert "<rss version=\"2.0\">" in rss.text

    # Verify mock portals & PDF endpoints serve valid HTML/PDFs
    assert client.get("/mock-portals/sebi").status_code == 200
    pdf_resp = client.get("/mock-portals/sebi/cir-2026-142.pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.content[:4] == b"%PDF"


def test_vercel_serverless_entrypoint_and_httpx_demo_crawl(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("REGPULSE_CRAWLER_MODE", "httpx")
    from api.index import app as vercel_app

    assert vercel_app is not None

    settings = Settings(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "regpulse.db",
        llm_provider="heuristic",
        alert_dry_run=True,
    )
    settings.ensure_dirs()
    app = create_app(settings)
    client = TestClient(app)

    client.post("/api/demo/seed-subscribers")
    r1 = client.post("/api/crawl", json={"mode": "demo", "wave": 1}).json()
    assert r1["run"]["errors"] == []
    assert r1["run"]["new_events"] == 6
    assert r1["run"]["deduped_skips"] == 1

    r2 = client.post("/api/crawl", json={"mode": "demo", "wave": 2}).json()
    assert r2["run"]["errors"] == []
    assert r2["run"]["new_events"] == 1
    assert r2["run"]["updated_events"] == 2
    assert r2["run"]["deduped_skips"] == 5
