from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class RegulatorSource(str, Enum):
    SEBI = "SEBI"
    RBI = "RBI"
    GST = "GST"
    EXCHANGE = "EXCHANGE"
    TENDER = "TENDER"


class ChangeType(str, Enum):
    NEW = "NEW"
    AMENDED = "AMENDED"
    CORRIGENDUM = "CORRIGENDUM"
    SUPERSEDED = "SUPERSEDED"
    REMOVED = "REMOVED"


class UrgencyLevel(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class AlertChannel(str, Enum):
    TELEGRAM = "TELEGRAM"
    WHATSAPP = "WHATSAPP"
    WEBHOOK = "WEBHOOK"


class PlanTier(str, Enum):
    STARTER_2K = "STARTER_2K"   # ₹2,000/mo — 2 regulators, Telegram/Webhook
    PRO_3_5K = "PRO_3_5K"       # ₹3,500/mo — 4 regulators, Telegram/WhatsApp/Webhook
    DESK_4K = "DESK_4K"         # ₹4,000/mo — All 5 regulators, multi-channel + priority diff alerts


PLAN_PRICING_INR: dict[PlanTier, int] = {
    PlanTier.STARTER_2K: 2000,
    PlanTier.PRO_3_5K: 3500,
    PlanTier.DESK_4K: 4000,
}


class RawListingItem(BaseModel):
    """Normalized item scraped from a messy regulatory portal listing page."""

    source: RegulatorSource
    portal_name: str
    portal_url: str
    item_url: str
    pdf_url: str | None = None
    raw_title: str
    raw_date: str | None = None
    raw_reference: str | None = None
    raw_snippet: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class FetchedDocument(BaseModel):
    """Downloaded and text-extracted document with dedupe fingerprints."""

    item: RawListingItem
    canonical_url: str
    content_type: str = "text/html"
    raw_bytes_sha256: str
    text_sha256: str
    simhash: str
    extracted_text: str
    page_count: int = 1
    pdf_local_path: str | None = None
    fetched_at: datetime = Field(default_factory=utc_now)


class ExtractedNotice(BaseModel):
    """Strict schema validated from LLM (or deterministic fallback) extraction."""

    regulator: RegulatorSource
    document_type: str = Field(..., min_length=2, max_length=120)
    reference_number: str = Field(..., min_length=1, max_length=160)
    title: str = Field(..., min_length=3, max_length=300)
    published_date: str | None = None
    effective_date: str | None = None
    compliance_deadline: str | None = None
    applicable_entities: list[str] = Field(default_factory=list)
    penalty_or_impact: str = ""
    action_items: list[str] = Field(default_factory=list)
    summary: str = Field(..., min_length=10, max_length=1500)
    key_clauses: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    urgency: UrgencyLevel = UrgencyLevel.MEDIUM
    extraction_method: str = "heuristic"
    confidence: float = Field(default=0.75, ge=0.0, le=1.0)

    @field_validator("applicable_entities", "action_items", "key_clauses", "tags", mode="before")
    @classmethod
    def _clean_string_lists(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [v.strip() for v in value.split(",") if v.strip()]
        return [str(v).strip() for v in value if str(v).strip()]

    @field_validator("reference_number", "title", "document_type", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> str:
        return " ".join(str(value or "").split())


class DiffSummary(BaseModel):
    """Structured diff between previous and current version of a regulatory notice or listing."""

    change_type: ChangeType
    previous_hash: str | None = None
    current_hash: str
    added_lines: list[str] = Field(default_factory=list)
    removed_lines: list[str] = Field(default_factory=list)
    unified_diff: str = ""
    changed_fields: list[str] = Field(default_factory=list)
    diff_summary: str = ""


class ChangeEvent(BaseModel):
    """Persisted regulatory change event emitted to subscriber feeds."""

    id: str = Field(default_factory=lambda: uuid4().hex[:12])
    source: RegulatorSource
    portal_name: str
    canonical_url: str
    pdf_url: str | None = None
    dedupe_key: str
    raw_bytes_sha256: str
    text_sha256: str
    simhash: str
    notice: ExtractedNotice
    diff: DiffSummary
    raw_text_preview: str = ""
    created_at: datetime = Field(default_factory=utc_now)


class SubscriberCreate(BaseModel):
    firm_name: str = Field(..., min_length=2, max_length=120)
    buyer_persona: str = Field(default="Chartered Accountant", max_length=80)
    plan_tier: PlanTier = PlanTier.PRO_3_5K
    channel: AlertChannel
    destination: str = Field(..., min_length=3, max_length=500)
    webhook_secret: str | None = None
    regulators: list[RegulatorSource] = Field(
        default_factory=lambda: list(RegulatorSource)
    )
    keywords: list[str] = Field(default_factory=list)
    min_urgency: UrgencyLevel = UrgencyLevel.LOW
    active: bool = True


class Subscriber(SubscriberCreate):
    id: str = Field(default_factory=lambda: uuid4().hex[:10])
    monthly_inr: int = 3500
    created_at: datetime = Field(default_factory=utc_now)


class AlertDelivery(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:12])
    event_id: str
    subscriber_id: str
    firm_name: str
    channel: AlertChannel
    destination: str
    status: str  # SENT | DRY_RUN | FAILED
    payload_preview: str
    response_code: int | None = None
    error_message: str | None = None
    delivered_at: datetime = Field(default_factory=utc_now)


class CrawlRunResult(BaseModel):
    run_id: str = Field(default_factory=lambda: uuid4().hex[:10])
    started_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = None
    sources_crawled: list[RegulatorSource] = Field(default_factory=list)
    items_discovered: int = 0
    new_events: int = 0
    updated_events: int = 0
    deduped_skips: int = 0
    alerts_dispatched: int = 0
    errors: list[str] = Field(default_factory=list)
