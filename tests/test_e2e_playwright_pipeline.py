from __future__ import annotations

import asyncio
import socket
import threading
from pathlib import Path

import pytest
import uvicorn

from regpulse.mock_portals import get_mock_url_overrides, portal_state
from regpulse.api.app import create_app
from regpulse.config import Settings
from regpulse.models import (
    AlertChannel,
    ChangeType,
    PlanTier,
    RegulatorSource,
    SubscriberCreate,
    UrgencyLevel,
)
from regpulse.pipeline.runner import run_crawl_pipeline
from regpulse.storage.db import Database


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.asyncio
async def test_e2e_playwright_crawl_dedupe_diff_and_webhook(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "regpulse.db",
        llm_provider="heuristic",
        alert_dry_run=True,
    )
    settings.ensure_dirs()
    app = create_app(settings)
    db: Database = app.state.db

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"

    # Register 2 subscribers: 1 Telegram (dry-run), 1 live loopback Webhook with HMAC secret
    db.create_subscriber(
        SubscriberCreate(
            firm_name="Alpha Brokers Pvt Ltd",
            plan_tier=PlanTier.DESK_4K,
            channel=AlertChannel.TELEGRAM,
            destination="-100112233",
            regulators=[RegulatorSource.SEBI, RegulatorSource.EXCHANGE],
            min_urgency=UrgencyLevel.MEDIUM,
        )
    )
    db.create_subscriber(
        SubscriberCreate(
            firm_name="Mehta CA Webhook",
            plan_tier=PlanTier.PRO_3_5K,
            channel=AlertChannel.WEBHOOK,
            destination=f"{base_url}/api/test-webhook-receiver",
            webhook_secret="test-secret-123",
            regulators=list(RegulatorSource),
            min_urgency=UrgencyLevel.LOW,
        )
    )

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        await asyncio.sleep(0.05)

    try:
        overrides = get_mock_url_overrides(base_url)

        # WAVE 1: 6 listed items across 5 portals (including 1 SEBI mirror with ?utm_source=mirror)
        portal_state.set_wave(1)
        run1, events1 = await run_crawl_pipeline(settings, db, url_overrides=overrides)

        assert run1.errors == []
        assert run1.items_discovered == 7
        assert run1.new_events == 6
        assert run1.deduped_skips == 1  # SEBI mirror link skipped!
        assert run1.alerts_dispatched > 0
        assert len(app.state.received_webhooks) == 6
        assert app.state.received_webhooks[0]["signature"].startswith("sha256=")

        # WAVE 2: SEBI circular gets Corrigendum, Tender gets Corrigendum-I, GST gets Notification 25
        # Unchanged RBI, Exchange, SEBI Order, GST-24, and SEBI mirror must be deduped!
        portal_state.set_wave(2)
        run2, events2 = await run_crawl_pipeline(settings, db, url_overrides=overrides)

        assert run2.errors == []
        assert run2.new_events == 1      # GST Notification 25/2026
        assert run2.updated_events == 2  # SEBI Corrigendum + Tender Corrigendum-I
        assert run2.deduped_skips == 5   # 4 unchanged + 1 SEBI mirror

        corrigenda = [e for e in events2 if e.diff.change_type == ChangeType.CORRIGENDUM]
        assert len(corrigenda) == 2
        sebi_corr = next(e for e in corrigenda if e.source == RegulatorSource.SEBI)
        assert sebi_corr.notice.compliance_deadline == "31 Dec 2026"
        assert "compliance_deadline" in sebi_corr.diff.changed_fields
    finally:
        server.should_exit = True
        thread.join(timeout=3)
