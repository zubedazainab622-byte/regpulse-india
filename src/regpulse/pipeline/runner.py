from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from typing import Any

from regpulse.alerts.dispatcher import dispatch_event_alerts
from regpulse.config import Settings
from regpulse.crawler.browser import PlaywrightCrawler
from regpulse.crawler.sources import BaseSourceConnector, build_connectors
from regpulse.models import (
    ChangeEvent,
    CrawlRunResult,
    ExtractedNotice,
    RegulatorSource,
)
from regpulse.pipeline.dedupe import evaluate_dedupe
from regpulse.pipeline.diff_engine import compute_diff
from regpulse.pipeline.extractor import StructuredExtractor
from regpulse.storage.db import Database

logger = logging.getLogger(__name__)


async def run_crawl_pipeline(
    settings: Settings,
    db: Database,
    connectors: list[BaseSourceConnector] | None = None,
    url_overrides: dict[RegulatorSource, str] | None = None,
    sources: list[RegulatorSource] | None = None,
    max_items_per_source: int = 15,
    asgi_app: Any | None = None,
) -> tuple[CrawlRunResult, list[ChangeEvent]]:
    """Run full Playwright crawl -> PDF parse -> dedupe -> diff -> LLM/schema extract -> alert pipeline."""
    active_connectors = connectors or build_connectors(
        url_overrides=url_overrides,
        sources=sources,
        max_items=max_items_per_source,
    )
    run = CrawlRunResult(sources_crawled=[c.source for c in active_connectors])
    db.save_crawl_run(run)

    extractor = StructuredExtractor(settings)
    emitted_events: list[ChangeEvent] = []

    async with PlaywrightCrawler(settings, asgi_app=asgi_app) as crawler:
        for connector in active_connectors:
            try:
                items = await connector.discover(crawler)
                run.items_discovered += len(items)

                snapshot_basis = "|".join(
                    sorted(f"{it.item_url}::{it.raw_title}" for it in items)
                )
                snapshot_hash = hashlib.sha256(snapshot_basis.encode("utf-8")).hexdigest()
                db.save_portal_snapshot(
                    connector.source,
                    connector.portal_url,
                    snapshot_hash,
                    [it.item_url for it in items],
                )
            except Exception as exc:
                msg = f"[{connector.source.value}] Portal discovery error: {exc}"
                logger.exception(msg)
                run.errors.append(msg)
                continue

            for item in items:
                try:
                    doc = await crawler.fetch_document(item)
                    decision = evaluate_dedupe(db, doc)

                    if decision.action in {"SKIP_EXACT", "SKIP_NEAR_DUP"}:
                        run.deduped_skips += 1
                        continue

                    notice = await extractor.extract(doc)

                    prev_text: str | None = None
                    prev_hash: str | None = None
                    prev_notice: ExtractedNotice | None = None
                    if decision.action == "UPDATED" and decision.previous_state:
                        prev_text = decision.previous_state["last_text"]
                        prev_hash = decision.previous_state["text_sha256"]
                        prev_notice = ExtractedNotice.model_validate_json(
                            decision.previous_state["last_notice_json"]
                        )

                    diff = compute_diff(
                        current_text=doc.extracted_text,
                        current_hash=doc.text_sha256,
                        current_notice=notice,
                        previous_text=prev_text,
                        previous_hash=prev_hash,
                        previous_notice=prev_notice,
                    )

                    event = ChangeEvent(
                        source=connector.source,
                        portal_name=connector.portal_name,
                        canonical_url=doc.canonical_url,
                        pdf_url=item.pdf_url,
                        dedupe_key=decision.dedupe_key,
                        raw_bytes_sha256=doc.raw_bytes_sha256,
                        text_sha256=doc.text_sha256,
                        simhash=doc.simhash,
                        notice=notice,
                        diff=diff,
                        raw_text_preview=doc.extracted_text[:1200],
                    )

                    db.upsert_document_state(
                        dedupe_key=decision.dedupe_key,
                        source=connector.source,
                        canonical_url=doc.canonical_url,
                        reference_number=notice.reference_number,
                        raw_bytes_sha256=doc.raw_bytes_sha256,
                        text_sha256=doc.text_sha256,
                        simhash=doc.simhash,
                        last_text=doc.extracted_text,
                        notice=notice,
                    )
                    db.save_change_event(event)
                    emitted_events.append(event)

                    if decision.action == "UPDATED":
                        run.updated_events += 1
                    else:
                        run.new_events += 1

                    deliveries = await dispatch_event_alerts(settings, db, event)
                    run.alerts_dispatched += len(deliveries)
                except Exception as exc:
                    msg = f"[{connector.source.value}] Document pipeline error for {item.item_url}: {exc}"
                    logger.exception(msg)
                    run.errors.append(msg)

    run.finished_at = datetime.now(timezone.utc)
    db.save_crawl_run(run)
    return run, emitted_events
