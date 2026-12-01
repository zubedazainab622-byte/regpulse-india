from __future__ import annotations

from regpulse.alerts.telegram import send_telegram_alert
from regpulse.alerts.webhook import send_webhook_alert
from regpulse.alerts.whatsapp import send_whatsapp_alert
from regpulse.config import Settings
from regpulse.models import (
    AlertChannel,
    AlertDelivery,
    ChangeEvent,
    Subscriber,
    UrgencyLevel,
)
from regpulse.storage.db import Database

_URGENCY_RANK = {
    UrgencyLevel.LOW: 1,
    UrgencyLevel.MEDIUM: 2,
    UrgencyLevel.HIGH: 3,
    UrgencyLevel.CRITICAL: 4,
}


def subscriber_matches_event(sub: Subscriber, event: ChangeEvent) -> bool:
    """Check regulator subscription, minimum urgency, and optional keyword filters."""
    if not sub.active:
        return False
    if event.source not in sub.regulators:
        return False
    if _URGENCY_RANK[event.notice.urgency] < _URGENCY_RANK[sub.min_urgency]:
        return False
    if sub.keywords:
        haystack = " ".join(
            [
                event.notice.title,
                event.notice.reference_number,
                event.notice.summary,
                " ".join(event.notice.tags),
                " ".join(event.notice.applicable_entities),
            ]
        ).lower()
        if not any(kw.lower().strip() in haystack for kw in sub.keywords if kw.strip()):
            return False
    return True


async def dispatch_event_alerts(
    settings: Settings, db: Database, event: ChangeEvent
) -> list[AlertDelivery]:
    """Send notifications to all matching active subscribers and persist delivery logs."""
    deliveries: list[AlertDelivery] = []
    for sub in db.list_subscribers(active_only=True):
        if not subscriber_matches_event(sub, event):
            continue
        if sub.channel == AlertChannel.TELEGRAM:
            delivery = await send_telegram_alert(settings, sub, event)
        elif sub.channel == AlertChannel.WHATSAPP:
            delivery = await send_whatsapp_alert(settings, sub, event)
        else:
            delivery = await send_webhook_alert(settings, sub, event)
        db.save_delivery(delivery)
        deliveries.append(delivery)
    return deliveries
