from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from regpulse.models import (
    PLAN_PRICING_INR,
    AlertChannel,
    AlertDelivery,
    ChangeEvent,
    CrawlRunResult,
    DiffSummary,
    ExtractedNotice,
    PlanTier,
    RegulatorSource,
    Subscriber,
    SubscriberCreate,
    UrgencyLevel,
)


class Database:
    """SQLite persistence layer for snapshots, documents, change events, subscribers, and alert logs."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS portal_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL,
                    portal_url TEXT NOT NULL,
                    snapshot_hash TEXT NOT NULL,
                    item_urls_json TEXT NOT NULL,
                    captured_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS document_states (
                    dedupe_key TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    canonical_url TEXT NOT NULL,
                    reference_number TEXT NOT NULL,
                    raw_bytes_sha256 TEXT NOT NULL,
                    text_sha256 TEXT NOT NULL,
                    simhash TEXT NOT NULL,
                    last_text TEXT NOT NULL,
                    last_notice_json TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_doc_states_bytes_hash
                    ON document_states(raw_bytes_sha256);
                CREATE INDEX IF NOT EXISTS idx_doc_states_text_hash
                    ON document_states(text_sha256);
                CREATE INDEX IF NOT EXISTS idx_doc_states_source_ref
                    ON document_states(source, reference_number);

                CREATE TABLE IF NOT EXISTS change_events (
                    id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    portal_name TEXT NOT NULL,
                    canonical_url TEXT NOT NULL,
                    pdf_url TEXT,
                    dedupe_key TEXT NOT NULL,
                    raw_bytes_sha256 TEXT NOT NULL,
                    text_sha256 TEXT NOT NULL,
                    simhash TEXT NOT NULL,
                    notice_json TEXT NOT NULL,
                    diff_json TEXT NOT NULL,
                    raw_text_preview TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_events_created_at
                    ON change_events(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_events_source
                    ON change_events(source);

                CREATE TABLE IF NOT EXISTS subscribers (
                    id TEXT PRIMARY KEY,
                    firm_name TEXT NOT NULL,
                    buyer_persona TEXT NOT NULL,
                    plan_tier TEXT NOT NULL,
                    monthly_inr INTEGER NOT NULL,
                    channel TEXT NOT NULL,
                    destination TEXT NOT NULL,
                    webhook_secret TEXT,
                    regulators_json TEXT NOT NULL,
                    keywords_json TEXT NOT NULL,
                    min_urgency TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS alert_deliveries (
                    id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    subscriber_id TEXT NOT NULL,
                    firm_name TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    destination TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_preview TEXT NOT NULL,
                    response_code INTEGER,
                    error_message TEXT,
                    delivered_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_deliveries_event
                    ON alert_deliveries(event_id);

                CREATE TABLE IF NOT EXISTS crawl_runs (
                    run_id TEXT PRIMARY KEY,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    sources_json TEXT NOT NULL,
                    items_discovered INTEGER NOT NULL,
                    new_events INTEGER NOT NULL,
                    updated_events INTEGER NOT NULL,
                    deduped_skips INTEGER NOT NULL,
                    alerts_dispatched INTEGER NOT NULL,
                    errors_json TEXT NOT NULL
                );
                """
            )

    # ------------------------------------------------------------------
    # Portal snapshots & document state
    # ------------------------------------------------------------------
    def save_portal_snapshot(
        self,
        source: RegulatorSource,
        portal_url: str,
        snapshot_hash: str,
        item_urls: list[str],
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO portal_snapshots (source, portal_url, snapshot_hash, item_urls_json, captured_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    source.value,
                    portal_url,
                    snapshot_hash,
                    json.dumps(item_urls),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def get_latest_portal_snapshot(
        self, source: RegulatorSource, portal_url: str
    ) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT * FROM portal_snapshots
                WHERE source = ? AND portal_url = ?
                ORDER BY id DESC LIMIT 1
                """,
                (source.value, portal_url),
            ).fetchone()
            return dict(row) if row else None

    def get_document_state(self, dedupe_key: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM document_states WHERE dedupe_key = ?",
                (dedupe_key,),
            ).fetchone()
            return dict(row) if row else None

    def find_document_by_hash(
        self, raw_bytes_sha256: str, text_sha256: str
    ) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT * FROM document_states
                WHERE raw_bytes_sha256 = ? OR text_sha256 = ?
                LIMIT 1
                """,
                (raw_bytes_sha256, text_sha256),
            ).fetchone()
            return dict(row) if row else None

    def list_simhashes_for_source(self, source: RegulatorSource) -> list[tuple[str, str]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT dedupe_key, simhash FROM document_states WHERE source = ?",
                (source.value,),
            ).fetchall()
            return [(r["dedupe_key"], r["simhash"]) for r in rows]

    def upsert_document_state(
        self,
        dedupe_key: str,
        source: RegulatorSource,
        canonical_url: str,
        reference_number: str,
        raw_bytes_sha256: str,
        text_sha256: str,
        simhash: str,
        last_text: str,
        notice: ExtractedNotice,
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO document_states (
                    dedupe_key, source, canonical_url, reference_number,
                    raw_bytes_sha256, text_sha256, simhash, last_text,
                    last_notice_json, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(dedupe_key) DO UPDATE SET
                    canonical_url = excluded.canonical_url,
                    reference_number = excluded.reference_number,
                    raw_bytes_sha256 = excluded.raw_bytes_sha256,
                    text_sha256 = excluded.text_sha256,
                    simhash = excluded.simhash,
                    last_text = excluded.last_text,
                    last_notice_json = excluded.last_notice_json,
                    last_seen_at = excluded.last_seen_at
                """,
                (
                    dedupe_key,
                    source.value,
                    canonical_url,
                    reference_number,
                    raw_bytes_sha256,
                    text_sha256,
                    simhash,
                    last_text,
                    notice.model_dump_json(),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    # ------------------------------------------------------------------
    # Change events
    # ------------------------------------------------------------------
    def save_change_event(self, event: ChangeEvent) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO change_events (
                    id, source, portal_name, canonical_url, pdf_url, dedupe_key,
                    raw_bytes_sha256, text_sha256, simhash, notice_json, diff_json,
                    raw_text_preview, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.id,
                    event.source.value,
                    event.portal_name,
                    event.canonical_url,
                    event.pdf_url,
                    event.dedupe_key,
                    event.raw_bytes_sha256,
                    event.text_sha256,
                    event.simhash,
                    event.notice.model_dump_json(),
                    event.diff.model_dump_json(),
                    event.raw_text_preview,
                    event.created_at.isoformat(),
                ),
            )

    def _row_to_event(self, row: sqlite3.Row) -> ChangeEvent:
        return ChangeEvent(
            id=row["id"],
            source=RegulatorSource(row["source"]),
            portal_name=row["portal_name"],
            canonical_url=row["canonical_url"],
            pdf_url=row["pdf_url"],
            dedupe_key=row["dedupe_key"],
            raw_bytes_sha256=row["raw_bytes_sha256"],
            text_sha256=row["text_sha256"],
            simhash=row["simhash"],
            notice=ExtractedNotice.model_validate_json(row["notice_json"]),
            diff=DiffSummary.model_validate_json(row["diff_json"]),
            raw_text_preview=row["raw_text_preview"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    def list_change_events(
        self,
        source: RegulatorSource | None = None,
        urgency: UrgencyLevel | None = None,
        query: str | None = None,
        limit: int = 50,
    ) -> list[ChangeEvent]:
        sql = "SELECT * FROM change_events WHERE 1=1"
        params: list[object] = []
        if source:
            sql += " AND source = ?"
            params.append(source.value)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit * 3 if (urgency or query) else limit)

        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        events = [self._row_to_event(r) for r in rows]

        if urgency:
            events = [e for e in events if e.notice.urgency == urgency]
        if query:
            q = query.lower().strip()
            events = [
                e
                for e in events
                if q in e.notice.title.lower()
                or q in e.notice.reference_number.lower()
                or q in e.notice.summary.lower()
                or any(q in t.lower() for t in e.notice.tags)
                or any(q in ent.lower() for ent in e.notice.applicable_entities)
            ]
        return events[:limit]

    def get_change_event(self, event_id: str) -> ChangeEvent | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM change_events WHERE id = ?", (event_id,)
            ).fetchone()
            return self._row_to_event(row) if row else None

    # ------------------------------------------------------------------
    # Subscribers
    # ------------------------------------------------------------------
    def create_subscriber(self, payload: SubscriberCreate) -> Subscriber:
        sub = Subscriber(
            **payload.model_dump(),
            monthly_inr=PLAN_PRICING_INR[payload.plan_tier],
        )
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO subscribers (
                    id, firm_name, buyer_persona, plan_tier, monthly_inr,
                    channel, destination, webhook_secret, regulators_json,
                    keywords_json, min_urgency, active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sub.id,
                    sub.firm_name,
                    sub.buyer_persona,
                    sub.plan_tier.value,
                    sub.monthly_inr,
                    sub.channel.value,
                    sub.destination,
                    sub.webhook_secret,
                    json.dumps([r.value for r in sub.regulators]),
                    json.dumps(sub.keywords),
                    sub.min_urgency.value,
                    1 if sub.active else 0,
                    sub.created_at.isoformat(),
                ),
            )
        return sub

    def _row_to_subscriber(self, row: sqlite3.Row) -> Subscriber:
        return Subscriber(
            id=row["id"],
            firm_name=row["firm_name"],
            buyer_persona=row["buyer_persona"],
            plan_tier=PlanTier(row["plan_tier"]),
            monthly_inr=row["monthly_inr"],
            channel=AlertChannel(row["channel"]),
            destination=row["destination"],
            webhook_secret=row["webhook_secret"],
            regulators=[RegulatorSource(r) for r in json.loads(row["regulators_json"])],
            keywords=json.loads(row["keywords_json"]),
            min_urgency=UrgencyLevel(row["min_urgency"]),
            active=bool(row["active"]),
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    def list_subscribers(self, active_only: bool = False) -> list[Subscriber]:
        sql = "SELECT * FROM subscribers"
        if active_only:
            sql += " WHERE active = 1"
        sql += " ORDER BY created_at DESC"
        with self._conn() as conn:
            rows = conn.execute(sql).fetchall()
        return [self._row_to_subscriber(r) for r in rows]

    def toggle_subscriber(self, subscriber_id: str, active: bool) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE subscribers SET active = ? WHERE id = ?",
                (1 if active else 0, subscriber_id),
            )
            return cur.rowcount > 0

    def delete_subscriber(self, subscriber_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM subscribers WHERE id = ?", (subscriber_id,))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Alert deliveries & crawl runs
    # ------------------------------------------------------------------
    def save_delivery(self, delivery: AlertDelivery) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO alert_deliveries (
                    id, event_id, subscriber_id, firm_name, channel, destination,
                    status, payload_preview, response_code, error_message, delivered_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    delivery.id,
                    delivery.event_id,
                    delivery.subscriber_id,
                    delivery.firm_name,
                    delivery.channel.value,
                    delivery.destination,
                    delivery.status,
                    delivery.payload_preview,
                    delivery.response_code,
                    delivery.error_message,
                    delivery.delivered_at.isoformat(),
                ),
            )

    def list_deliveries(self, limit: int = 50) -> list[AlertDelivery]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM alert_deliveries ORDER BY delivered_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            AlertDelivery(
                id=r["id"],
                event_id=r["event_id"],
                subscriber_id=r["subscriber_id"],
                firm_name=r["firm_name"],
                channel=AlertChannel(r["channel"]),
                destination=r["destination"],
                status=r["status"],
                payload_preview=r["payload_preview"],
                response_code=r["response_code"],
                error_message=r["error_message"],
                delivered_at=datetime.fromisoformat(r["delivered_at"]),
            )
            for r in rows
        ]

    def save_crawl_run(self, run: CrawlRunResult) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO crawl_runs (
                    run_id, started_at, finished_at, sources_json, items_discovered,
                    new_events, updated_events, deduped_skips, alerts_dispatched, errors_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    finished_at = excluded.finished_at,
                    items_discovered = excluded.items_discovered,
                    new_events = excluded.new_events,
                    updated_events = excluded.updated_events,
                    deduped_skips = excluded.deduped_skips,
                    alerts_dispatched = excluded.alerts_dispatched,
                    errors_json = excluded.errors_json
                """,
                (
                    run.run_id,
                    run.started_at.isoformat(),
                    run.finished_at.isoformat() if run.finished_at else None,
                    json.dumps([s.value for s in run.sources_crawled]),
                    run.items_discovered,
                    run.new_events,
                    run.updated_events,
                    run.deduped_skips,
                    run.alerts_dispatched,
                    json.dumps(run.errors),
                ),
            )

    def list_crawl_runs(self, limit: int = 20) -> list[CrawlRunResult]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM crawl_runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            CrawlRunResult(
                run_id=r["run_id"],
                started_at=datetime.fromisoformat(r["started_at"]),
                finished_at=(
                    datetime.fromisoformat(r["finished_at"]) if r["finished_at"] else None
                ),
                sources_crawled=[
                    RegulatorSource(s) for s in json.loads(r["sources_json"])
                ],
                items_discovered=r["items_discovered"],
                new_events=r["new_events"],
                updated_events=r["updated_events"],
                deduped_skips=r["deduped_skips"],
                alerts_dispatched=r["alerts_dispatched"],
                errors=json.loads(r["errors_json"]),
            )
            for r in rows
        ]

    def get_metrics(self) -> dict:
        with self._conn() as conn:
            total_events = conn.execute("SELECT COUNT(*) FROM change_events").fetchone()[0]
            total_docs = conn.execute("SELECT COUNT(*) FROM document_states").fetchone()[0]
            active_subs = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(monthly_inr), 0) FROM subscribers WHERE active = 1"
            ).fetchone()
            total_deliveries = conn.execute(
                "SELECT COUNT(*) FROM alert_deliveries"
            ).fetchone()[0]
            by_source_rows = conn.execute(
                "SELECT source, COUNT(*) as cnt FROM change_events GROUP BY source"
            ).fetchall()
        return {
            "total_events": total_events,
            "unique_tracked_documents": total_docs,
            "active_subscribers": active_subs[0],
            "mrr_inr": active_subs[1],
            "total_deliveries": total_deliveries,
            "events_by_source": {r["source"]: r["cnt"] for r in by_source_rows},
        }
