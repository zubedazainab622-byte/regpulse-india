from __future__ import annotations

import httpx

from regpulse.alerts.formatters import format_telegram_html
from regpulse.config import Settings
from regpulse.models import AlertChannel, AlertDelivery, ChangeEvent, Subscriber


async def send_telegram_alert(
    settings: Settings, subscriber: Subscriber, event: ChangeEvent
) -> AlertDelivery:
    message = format_telegram_html(event)
    if settings.alert_dry_run or not settings.telegram_bot_token:
        return AlertDelivery(
            event_id=event.id,
            subscriber_id=subscriber.id,
            firm_name=subscriber.firm_name,
            channel=AlertChannel.TELEGRAM,
            destination=subscriber.destination,
            status="DRY_RUN",
            payload_preview=message[:600],
            response_code=200,
        )

    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                url,
                json={
                    "chat_id": subscriber.destination,
                    "text": message,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
            )
            ok = resp.status_code < 300
            return AlertDelivery(
                event_id=event.id,
                subscriber_id=subscriber.id,
                firm_name=subscriber.firm_name,
                channel=AlertChannel.TELEGRAM,
                destination=subscriber.destination,
                status="SENT" if ok else "FAILED",
                payload_preview=message[:600],
                response_code=resp.status_code,
                error_message=None if ok else resp.text[:300],
            )
    except Exception as exc:
        return AlertDelivery(
            event_id=event.id,
            subscriber_id=subscriber.id,
            firm_name=subscriber.firm_name,
            channel=AlertChannel.TELEGRAM,
            destination=subscriber.destination,
            status="FAILED",
            payload_preview=message[:600],
            error_message=str(exc)[:300],
        )
