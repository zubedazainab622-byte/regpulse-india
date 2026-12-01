from __future__ import annotations

import html
from typing import Any

from regpulse.models import ChangeEvent


def format_telegram_html(event: ChangeEvent) -> str:
    n = event.notice
    d = event.diff
    badge = {
        "CRITICAL": "🚨 CRITICAL",
        "HIGH": "🔴 HIGH",
        "MEDIUM": "🟡 MEDIUM",
        "LOW": "🟢 LOW",
    }.get(n.urgency.value, n.urgency.value)

    lines = [
        f"<b>[{html.escape(n.regulator.value)}] {html.escape(d.change_type.value)} • {badge}</b>",
        f"<b>{html.escape(n.title)}</b>",
        f"Ref: <code>{html.escape(n.reference_number)}</code>",
    ]
    if n.compliance_deadline:
        lines.append(f"Deadline: <b>{html.escape(n.compliance_deadline)}</b>")
    if n.effective_date:
        lines.append(f"Effective: {html.escape(n.effective_date)}")
    if n.applicable_entities:
        lines.append(f"Applies to: {html.escape(', '.join(n.applicable_entities[:4]))}")

    lines.append("")
    lines.append(html.escape(n.summary))

    if d.change_type.value != "NEW":
        lines.append("")
        lines.append(f"<b>Diff:</b> {html.escape(d.diff_summary)}")

    if n.action_items:
        lines.append("")
        lines.append("<b>Action Items:</b>")
        for item in n.action_items[:3]:
            lines.append(f"• {html.escape(item)}")

    link = event.pdf_url or event.canonical_url
    lines.append(f'\n<a href="{html.escape(link)}">View Official Document</a>')
    return "\n".join(lines)


def format_whatsapp_text(event: ChangeEvent) -> str:
    n = event.notice
    d = event.diff
    lines = [
        f"*[{n.regulator.value} | {d.change_type.value} | {n.urgency.value}]*",
        f"*{n.title}*",
        f"Ref: {n.reference_number}",
    ]
    if n.compliance_deadline:
        lines.append(f"Deadline: *{n.compliance_deadline}*")
    if n.applicable_entities:
        lines.append(f"Who: {', '.join(n.applicable_entities[:3])}")
    lines.append("")
    lines.append(n.summary)
    if d.change_type.value != "NEW":
        lines.append(f"\nChange Diff: {d.diff_summary}")
    if n.action_items:
        lines.append("\nNext Steps:")
        for idx, item in enumerate(n.action_items[:3], start=1):
            lines.append(f"{idx}. {item}")
    lines.append(f"\nSource: {event.pdf_url or event.canonical_url}")
    return "\n".join(lines)


def format_webhook_payload(event: ChangeEvent) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "event_type": "regulatory.change",
        "event_id": event.id,
        "detected_at": event.created_at.isoformat(),
        "source": event.source.value,
        "portal_name": event.portal_name,
        "canonical_url": event.canonical_url,
        "pdf_url": event.pdf_url,
        "dedupe_key": event.dedupe_key,
        "notice": event.notice.model_dump(mode="json"),
        "diff": event.diff.model_dump(mode="json"),
    }
