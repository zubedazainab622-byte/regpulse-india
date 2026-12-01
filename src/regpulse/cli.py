from __future__ import annotations

import argparse
import asyncio
import json
import threading
import time

import uvicorn

from regpulse.mock_portals import get_mock_url_overrides, portal_state
from regpulse.api.app import create_app
from regpulse.config import get_settings
from regpulse.models import (
    AlertChannel,
    PlanTier,
    RegulatorSource,
    SubscriberCreate,
    UrgencyLevel,
)
from regpulse.pipeline.runner import run_crawl_pipeline
from regpulse.storage.db import Database


def cmd_serve(args: argparse.Namespace) -> None:
    settings = get_settings()
    app = create_app(settings)
    uvicorn.run(app, host=args.host, port=args.port)


async def _run_cli_demo() -> None:
    settings = get_settings()
    app = create_app(settings)
    db: Database = app.state.db

    if not db.list_subscribers():
        db.create_subscriber(
            SubscriberCreate(
                firm_name="Mehta & Associates CA",
                buyer_persona="Chartered Accountant",
                plan_tier=PlanTier.PRO_3_5K,
                channel=AlertChannel.WHATSAPP,
                destination="+919820112233",
                regulators=[RegulatorSource.GST, RegulatorSource.RBI, RegulatorSource.SEBI],
                min_urgency=UrgencyLevel.MEDIUM,
            )
        )
        db.create_subscriber(
            SubscriberCreate(
                firm_name="Zenith Broking Desk",
                buyer_persona="Stock Broker",
                plan_tier=PlanTier.DESK_4K,
                channel=AlertChannel.TELEGRAM,
                destination="-1002398471122",
                regulators=[RegulatorSource.SEBI, RegulatorSource.EXCHANGE],
                min_urgency=UrgencyLevel.HIGH,
            )
        )

    config = uvicorn.Config(app, host="127.0.0.1", port=8765, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        await asyncio.sleep(0.1)

    try:
        overrides = get_mock_url_overrides("http://127.0.0.1:8765")
        portal_state.set_wave(1)
        run1, events1 = await run_crawl_pipeline(settings, db, url_overrides=overrides)
        print("=== WAVE 1 (Initial Crawl) ===")
        print(json.dumps(run1.model_dump(mode="json"), indent=2))
        print(f"Emitted {len(events1)} events")

        portal_state.set_wave(2)
        run2, events2 = await run_crawl_pipeline(settings, db, url_overrides=overrides)
        print("\n=== WAVE 2 (Corrigenda, Amendments & Dedupe Skips) ===")
        print(json.dumps(run2.model_dump(mode="json"), indent=2))
        for ev in events2:
            print(f"- [{ev.source.value} | {ev.diff.change_type.value}] {ev.notice.reference_number}: {ev.diff.diff_summary}")
    finally:
        server.should_exit = True
        thread.join(timeout=3)


async def _run_live_crawl(sources_csv: str | None) -> None:
    settings = get_settings()
    db = Database(settings.db_path)
    sources = (
        [RegulatorSource(s.strip().upper()) for s in sources_csv.split(",") if s.strip()]
        if sources_csv
        else None
    )
    run, events = await run_crawl_pipeline(settings, db, sources=sources)
    print(json.dumps(run.model_dump(mode="json"), indent=2))
    print(f"Emitted {len(events)} change events.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="regpulse", description="RegPulse India CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    serve_p = sub.add_parser("serve", help="Start FastAPI dashboard & API server")
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=8000)

    sub.add_parser("demo", help="Run end-to-end Wave 1 + Wave 2 Playwright demo against mock portals")

    crawl_p = sub.add_parser("crawl", help="Crawl live Indian regulatory portals")
    crawl_p.add_argument("--sources", default="", help="Comma-separated sources: SEBI,RBI,GST,EXCHANGE,TENDER")

    args = parser.parse_args()
    if args.command == "serve":
        cmd_serve(args)
    elif args.command == "demo":
        asyncio.run(_run_cli_demo())
    elif args.command == "crawl":
        asyncio.run(_run_live_crawl(args.sources or None))


if __name__ == "__main__":
    main()
