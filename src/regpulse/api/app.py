from __future__ import annotations

import os
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from regpulse.mock_portals import get_mock_url_overrides, portal_state
from regpulse.mock_portals import router as mock_portal_router
from regpulse.config import Settings, get_settings
from regpulse.models import (
    AlertChannel,
    PlanTier,
    RegulatorSource,
    SubscriberCreate,
    UrgencyLevel,
)
from regpulse.pipeline.runner import run_crawl_pipeline
from regpulse.storage.db import Database


class CrawlTriggerRequest(BaseModel):
    mode: str = "demo"  # "demo" | "live"
    wave: int = 1
    sources: list[RegulatorSource] | None = None
    max_items_per_source: int = 10


class ToggleSubscriberRequest(BaseModel):
    active: bool


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    db = Database(cfg.db_path)
    received_webhooks: list[dict[str, Any]] = []

    app = FastAPI(
        title="RegPulse India",
        description="Change-detection feeds on messy Indian regulatory data (SEBI, RBI, GST, Exchange, State Tenders)",
        version="0.1.0",
    )
    app.state.settings = cfg
    app.state.db = db
    app.state.received_webhooks = received_webhooks

    app.include_router(mock_portal_router)

    ui_path = Path(__file__).resolve().parent.parent / "ui" / "index.html"

    @app.get("/", response_class=HTMLResponse)
    async def dashboard() -> str:
        if ui_path.exists():
            return ui_path.read_text(encoding="utf-8")
        return "<h1>RegPulse India API</h1><p>UI file not found.</p>"

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "regpulse-india"}

    @app.get("/api/metrics")
    async def metrics() -> dict[str, Any]:
        return db.get_metrics()

    @app.get("/api/events")
    async def list_events(
        source: RegulatorSource | None = None,
        urgency: UrgencyLevel | None = None,
        q: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[dict[str, Any]]:
        events = db.list_change_events(source=source, urgency=urgency, query=q, limit=limit)
        return [e.model_dump(mode="json") for e in events]

    @app.get("/api/events/{event_id}")
    async def get_event(event_id: str) -> dict[str, Any]:
        ev = db.get_change_event(event_id)
        if not ev:
            raise HTTPException(status_code=404, detail="Event not found")
        return ev.model_dump(mode="json")

    @app.get("/api/feed.xml")
    async def rss_feed(source: RegulatorSource | None = None) -> Response:
        events = db.list_change_events(source=source, limit=30)
        items_xml: list[str] = []
        for ev in events:
            n = ev.notice
            link = escape(ev.pdf_url or ev.canonical_url)
            desc = escape(
                f"[{ev.diff.change_type.value}] {n.reference_number} | Urgency: {n.urgency.value}\n"
                f"{n.summary}\nDiff: {ev.diff.diff_summary}"
            )
            items_xml.append(
                f"""    <item>
      <title>[{escape(ev.source.value)} • {escape(ev.diff.change_type.value)}] {escape(n.title)}</title>
      <link>{link}</link>
      <guid isPermaLink="false">{escape(ev.id)}</guid>
      <pubDate>{ev.created_at.strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate>
      <description>{desc}</description>
    </item>"""
            )
        xml = f"""<?xml version="1.0" encoding="UTF-8" ?>
<rss version="2.0">
  <channel>
    <title>RegPulse India — Regulatory Change Feed</title>
    <link>http://127.0.0.1:8000/</link>
    <description>Structured SEBI, RBI, GST, Exchange &amp; State Tender change alerts</description>
{chr(10).join(items_xml)}
  </channel>
</rss>"""
        return Response(content=xml, media_type="application/rss+xml")

    @app.get("/api/subscribers")
    async def list_subscribers() -> list[dict[str, Any]]:
        return [s.model_dump(mode="json") for s in db.list_subscribers()]

    @app.post("/api/subscribers")
    async def create_subscriber(payload: SubscriberCreate) -> dict[str, Any]:
        sub = db.create_subscriber(payload)
        return sub.model_dump(mode="json")

    @app.patch("/api/subscribers/{subscriber_id}")
    async def toggle_subscriber(
        subscriber_id: str, body: ToggleSubscriberRequest
    ) -> dict[str, Any]:
        ok = db.toggle_subscriber(subscriber_id, body.active)
        if not ok:
            raise HTTPException(status_code=404, detail="Subscriber not found")
        return {"id": subscriber_id, "active": body.active}

    @app.delete("/api/subscribers/{subscriber_id}")
    async def delete_subscriber(subscriber_id: str) -> dict[str, Any]:
        ok = db.delete_subscriber(subscriber_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Subscriber not found")
        return {"deleted": subscriber_id}

    @app.get("/api/deliveries")
    async def list_deliveries(limit: int = Query(default=50, ge=1, le=200)) -> list[dict[str, Any]]:
        return [d.model_dump(mode="json") for d in db.list_deliveries(limit=limit)]

    @app.get("/api/runs")
    async def list_runs(limit: int = Query(default=20, ge=1, le=100)) -> list[dict[str, Any]]:
        return [r.model_dump(mode="json") for r in db.list_crawl_runs(limit=limit)]

    @app.post("/api/crawl")
    async def trigger_crawl(request: Request, body: CrawlTriggerRequest) -> dict[str, Any]:
        overrides = None
        asgi_app = None
        if body.mode == "demo":
            portal_state.set_wave(body.wave)
            if os.environ.get("VERCEL") or os.environ.get("REGPULSE_CRAWLER_MODE") == "httpx":
                base_url = "http://mock-internal"
                asgi_app = app
            else:
                base_url = str(request.base_url).rstrip("/")
            overrides = get_mock_url_overrides(base_url)

        run, events = await run_crawl_pipeline(
            settings=cfg,
            db=db,
            url_overrides=overrides,
            sources=body.sources,
            max_items_per_source=body.max_items_per_source,
            asgi_app=asgi_app,
        )
        return {
            "run": run.model_dump(mode="json"),
            "events_emitted": [e.model_dump(mode="json") for e in events],
        }

    @app.post("/api/demo/seed-subscribers")
    async def seed_demo_subscribers(request: Request) -> list[dict[str, Any]]:
        existing = db.list_subscribers()
        if existing:
            return [s.model_dump(mode="json") for s in existing]
        base = str(request.base_url).rstrip("/")
        seeds = [
            SubscriberCreate(
                firm_name="Mehta & Associates Chartered Accountants",
                buyer_persona="CA Firm (Tax & Audit)",
                plan_tier=PlanTier.PRO_3_5K,
                channel=AlertChannel.WHATSAPP,
                destination="+919820112233",
                regulators=[RegulatorSource.GST, RegulatorSource.RBI, RegulatorSource.SEBI],
                keywords=[],
                min_urgency=UrgencyLevel.MEDIUM,
            ),
            SubscriberCreate(
                firm_name="Zenith Broking Compliance Desk",
                buyer_persona="Small Stock Broker",
                plan_tier=PlanTier.DESK_4K,
                channel=AlertChannel.TELEGRAM,
                destination="-1002398471122",
                regulators=[RegulatorSource.SEBI, RegulatorSource.EXCHANGE, RegulatorSource.RBI],
                keywords=["margin", "settlement", "broker", "surveillance", "adjudication", "kyc"],
                min_urgency=UrgencyLevel.HIGH,
            ),
            SubscriberCreate(
                firm_name="LexFin Regulatory Advisory LLP",
                buyer_persona="Compliance Consultant",
                plan_tier=PlanTier.STARTER_2K,
                channel=AlertChannel.WEBHOOK,
                destination=urljoin(base + "/", "api/test-webhook-receiver"),
                webhook_secret="regpulse-demo-secret",
                regulators=list(RegulatorSource),
                keywords=[],
                min_urgency=UrgencyLevel.LOW,
            ),
        ]
        created = [db.create_subscriber(s) for s in seeds]
        return [s.model_dump(mode="json") for s in created]

    @app.post("/api/test-webhook-receiver")
    async def test_webhook_receiver(request: Request) -> dict[str, Any]:
        payload = await request.json()
        received_webhooks.insert(
            0,
            {
                "signature": request.headers.get("x-regpulse-signature"),
                "event": request.headers.get("x-regpulse-event"),
                "payload": payload,
            },
        )
        del received_webhooks[30:]
        return {"received": True, "event_id": payload.get("event_id")}

    @app.get("/api/test-webhook-receiver")
    async def list_received_webhooks() -> list[dict[str, Any]]:
        return received_webhooks

    return app


app = create_app()
