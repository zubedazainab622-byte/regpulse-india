from __future__ import annotations

import httpx

from regpulse.alerts.formatters import format_whatsapp_text
from regpulse.config import Settings
from regpulse.models import AlertChannel, AlertDelivery, ChangeEvent, Subscriber


async def send_whatsapp_alert(
    settings: Settings, subscriber: Subscriber, event: ChangeEvent
) -> AlertDelivery:
    body = format_whatsapp_text(event)
    has_meta = bool(settings.whatsapp_meta_token and settings.whatsapp_meta_phone_id)
    has_twilio = bool(
        settings.twilio_account_sid
        and settings.twilio_auth_token
        and settings.twilio_whatsapp_from
    )

    if settings.alert_dry_run or (not has_meta and not has_twilio):
        return AlertDelivery(
            event_id=event.id,
            subscriber_id=subscriber.id,
            firm_name=subscriber.firm_name,
            channel=AlertChannel.WHATSAPP,
            destination=subscriber.destination,
            status="DRY_RUN",
            payload_preview=body[:600],
            response_code=200,
        )

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            if settings.whatsapp_provider == "twilio" and has_twilio:
                url = (
                    f"https://api.twilio.com/2010-04-01/Accounts/"
                    f"{settings.twilio_account_sid}/Messages.json"
                )
                to_num = (
                    subscriber.destination
                    if subscriber.destination.startswith("whatsapp:")
                    else f"whatsapp:{subscriber.destination}"
                )
                from_num = (
                    settings.twilio_whatsapp_from
                    if settings.twilio_whatsapp_from.startswith("whatsapp:")
                    else f"whatsapp:{settings.twilio_whatsapp_from}"
                )
                resp = await client.post(
                    url,
                    auth=(settings.twilio_account_sid, settings.twilio_auth_token),
                    data={"From": from_num, "To": to_num, "Body": body},
                )
            else:
                url = (
                    f"https://graph.facebook.com/v21.0/"
                    f"{settings.whatsapp_meta_phone_id}/messages"
                )
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {settings.whatsapp_meta_token}"},
                    json={
                        "messaging_product": "whatsapp",
                        "to": subscriber.destination.lstrip("+"),
                        "type": "text",
                        "text": {"preview_url": False, "body": body},
                    },
                )
            ok = resp.status_code < 300
            return AlertDelivery(
                event_id=event.id,
                subscriber_id=subscriber.id,
                firm_name=subscriber.firm_name,
                channel=AlertChannel.WHATSAPP,
                destination=subscriber.destination,
                status="SENT" if ok else "FAILED",
                payload_preview=body[:600],
                response_code=resp.status_code,
                error_message=None if ok else resp.text[:300],
            )
    except Exception as exc:
        return AlertDelivery(
            event_id=event.id,
            subscriber_id=subscriber.id,
            firm_name=subscriber.firm_name,
            channel=AlertChannel.WHATSAPP,
            destination=subscriber.destination,
            status="FAILED",
            payload_preview=body[:600],
            error_message=str(exc)[:300],
        )
