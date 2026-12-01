from pathlib import Path

import pytest

from regpulse.alerts.dispatcher import dispatch_event_alerts, subscriber_matches_event
from regpulse.alerts.formatters import format_telegram_html, format_whatsapp_text
from regpulse.alerts.webhook import sign_webhook_payload
from regpulse.config import Settings
from regpulse.models import (
    AlertChannel,
    ChangeEvent,
    ChangeType,
    DiffSummary,
    ExtractedNotice,
    PlanTier,
    RegulatorSource,
    SubscriberCreate,
    UrgencyLevel,
)
from regpulse.storage.db import Database


def _sample_event() -> ChangeEvent:
    notice = ExtractedNotice(
        regulator=RegulatorSource.SEBI,
        document_type="Corrigendum",
        reference_number="SEBI/HO/MRD/2026/142",
        title="Corrigendum: Margin Collection Timeline",
        compliance_deadline="31 Dec 2026",
        applicable_entities=["Stock Brokers", "Clearing Members"],
        penalty_or_impact="Rs. 1,00,000 per day under Section 15HB",
        action_items=["Update RMS margin check"],
        summary="SEBI extends margin collection compliance deadline to 31 Dec 2026.",
        tags=["sebi", "margin", "broker"],
        urgency=UrgencyLevel.HIGH,
    )
    return ChangeEvent(
        source=RegulatorSource.SEBI,
        portal_name="SEBI",
        canonical_url="https://www.sebi.gov.in/cir/142.pdf",
        pdf_url="https://www.sebi.gov.in/cir/142.pdf",
        dedupe_key="SEBI:REF:SEBI/HO/MRD/2026/142",
        raw_bytes_sha256="a" * 64,
        text_sha256="b" * 64,
        simhash="0" * 16,
        notice=notice,
        diff=DiffSummary(
            change_type=ChangeType.CORRIGENDUM,
            current_hash="b" * 64,
            diff_summary="Deadline shifted: 15 Dec 2026 -> 31 Dec 2026",
        ),
    )


@pytest.mark.asyncio
async def test_alert_filtering_and_dry_run_dispatch(tmp_path: Path):
    db = Database(tmp_path / "alerts.db")
    settings = Settings(db_path=tmp_path / "alerts.db", data_dir=tmp_path, alert_dry_run=True)

    sub_match = db.create_subscriber(
        SubscriberCreate(
            firm_name="Zenith Brokers",
            plan_tier=PlanTier.DESK_4K,
            channel=AlertChannel.TELEGRAM,
            destination="-100998877",
            regulators=[RegulatorSource.SEBI],
            keywords=["margin"],
            min_urgency=UrgencyLevel.HIGH,
        )
    )
    sub_gst_only = db.create_subscriber(
        SubscriberCreate(
            firm_name="GST Only CA",
            plan_tier=PlanTier.STARTER_2K,
            channel=AlertChannel.WHATSAPP,
            destination="+919900000000",
            regulators=[RegulatorSource.GST],
            min_urgency=UrgencyLevel.LOW,
        )
    )

    event = _sample_event()
    assert subscriber_matches_event(sub_match, event) is True
    assert subscriber_matches_event(sub_gst_only, event) is False

    deliveries = await dispatch_event_alerts(settings, db, event)
    assert len(deliveries) == 1
    assert deliveries[0].status == "DRY_RUN"
    assert deliveries[0].subscriber_id == sub_match.id
    assert "SEBI/HO/MRD/2026/142" in format_telegram_html(event)
    assert "31 Dec 2026" in format_whatsapp_text(event)


def test_webhook_hmac_signature():
    sig = sign_webhook_payload(b'{"hello":"world"}', "top-secret")
    assert sig.startswith("sha256=")
    assert len(sig) == 71
