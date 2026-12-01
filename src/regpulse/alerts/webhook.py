from __future__ import annotations

import hashlib
import hmac
import json

import httpx

from regpulse.alerts.formatters import format_webhook_payload
from regpulse.config import Settings
from regpulse.models import AlertChannel, AlertDelivery, ChangeEvent, Subscriber


def sign_webhook_payload(payload_bytes: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


async def send_webhook_alert(
    settings: Settings, subscriber: Subscriber, event: ChangeEvent
) -> AlertDelivery:
    payload = format_webhook_payload(event)
    body_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    preview = json.dumps(payload, indent=2, ensure_ascii=False)[:600]

    # Allow real HTTP delivery to local test/loopback webhooks even in dry_run mode
    is_local_http = subscriber.destination.startswith(
        ("http://127.0.0.1", "http://localhost")
    )
    if settings.alert_dry_run and not is_local_http:
        return AlertDelivery(
            event_id=event.id,
            subscriber_id=subscriber.id,
            firm_name=subscriber.firm_name,
            channel=AlertChannel.WEBHOOK,
            destination=subscriber.destination,
            status="DRY_RUN",
            payload_preview=preview,
            response_code=200,
        )

    headers = {
        "Content-Type": "application/json",
        "X-RegPulse-Event": "regulatory.change",
        "X-RegPulse-Delivery": event.id,
    }
    if subscriber.webhook_secret:
        headers["X-RegPulse-Signature"] = sign_webhook_payload(
            body_bytes, subscriber.webhook_secret
        )

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                subscriber.destination, content=body_bytes, headers=headers
            )
            ok = resp.status_code < 300
            return AlertDelivery(
                event_id=event.id,
                subscriber_id=subscriber.id,
                firm_name=subscriber.firm_name,
                channel=AlertChannel.WEBHOOK,
                destination=subscriber.destination,
                status="SENT" if ok else "FAILED",
                payload_preview=preview,
                response_code=resp.status_code,
                error_message=None if ok else resp.text[:300],
            )
    except Exception as exc:
        return AlertDelivery(
            event_id=event.id,
            subscriber_id=subscriber.id,
            firm_name=subscriber.firm_name,
            channel=AlertChannel.WEBHOOK,
            destination=subscriber.destination,
            status="FAILED",
            payload_preview=preview,
            error_message=str(exc)[:300],
        )
