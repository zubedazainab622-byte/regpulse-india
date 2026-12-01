from __future__ import annotations

import difflib
import re

from regpulse.models import ChangeType, DiffSummary, ExtractedNotice


def _detect_change_type(
    is_update: bool, text: str, title: str
) -> ChangeType:
    combined = f"{title}\n{text[:1500]}".lower()
    if "corrigendum" in combined or "errata" in combined:
        return ChangeType.CORRIGENDUM
    if "supersession" in combined or "superseded" in combined or "repealed" in combined:
        return ChangeType.SUPERSEDED
    if is_update or "amendment" in combined or "amended" in combined or "extension of timeline" in combined:
        return ChangeType.AMENDED
    return ChangeType.NEW


def compute_diff(
    current_text: str,
    current_hash: str,
    current_notice: ExtractedNotice,
    previous_text: str | None = None,
    previous_hash: str | None = None,
    previous_notice: ExtractedNotice | None = None,
) -> DiffSummary:
    """Compute line-level unified diff and structured field changes between versions."""
    is_update = previous_text is not None
    change_type = _detect_change_type(is_update, current_text, current_notice.title)

    if not is_update:
        preview_lines = [line for line in current_text.splitlines() if line.strip()][:8]
        return DiffSummary(
            change_type=change_type,
            previous_hash=None,
            current_hash=current_hash,
            added_lines=preview_lines,
            removed_lines=[],
            unified_diff="\n".join(f"+ {line}" for line in preview_lines),
            changed_fields=["new_document"],
            diff_summary=(
                f"New {current_notice.regulator.value} {current_notice.document_type} detected: "
                f"{current_notice.reference_number}."
            ),
        )

    prev_lines = [l.strip() for l in previous_text.splitlines() if l.strip()]
    curr_lines = [l.strip() for l in current_text.splitlines() if l.strip()]

    diff_lines = list(
        difflib.unified_diff(
            prev_lines,
            curr_lines,
            fromfile="previous_version",
            tofile="current_version",
            lineterm="",
            n=2,
        )
    )
    added = [
        line[1:].strip()
        for line in diff_lines
        if line.startswith("+") and not line.startswith("+++")
    ]
    removed = [
        line[1:].strip()
        for line in diff_lines
        if line.startswith("-") and not line.startswith("---")
    ]

    changed_fields: list[str] = []
    if previous_notice:
        for field_name in (
            "title",
            "effective_date",
            "compliance_deadline",
            "penalty_or_impact",
            "applicable_entities",
            "action_items",
            "urgency",
        ):
            if getattr(previous_notice, field_name) != getattr(current_notice, field_name):
                changed_fields.append(field_name)

    highlights: list[str] = []
    if changed_fields:
        highlights.append(f"Changed fields: {', '.join(changed_fields)}.")
    if added:
        highlights.append(f"+{len(added)} added line(s)")
    if removed:
        highlights.append(f"-{len(removed)} removed line(s)")
    if previous_notice and previous_notice.compliance_deadline != current_notice.compliance_deadline:
        highlights.append(
            f"Deadline shifted: {previous_notice.compliance_deadline or 'None'} -> "
            f"{current_notice.compliance_deadline or 'None'}"
        )

    summary = (
        f"{change_type.value} on {current_notice.reference_number}: "
        + (" ".join(highlights) if highlights else "Document text updated.")
    )

    return DiffSummary(
        change_type=change_type,
        previous_hash=previous_hash,
        current_hash=current_hash,
        added_lines=added[:25],
        removed_lines=removed[:25],
        unified_diff="\n".join(diff_lines[:120]),
        changed_fields=changed_fields,
        diff_summary=summary,
    )
