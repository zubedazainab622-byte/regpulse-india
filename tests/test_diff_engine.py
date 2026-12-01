from regpulse.models import ChangeType, ExtractedNotice, RegulatorSource, UrgencyLevel
from regpulse.pipeline.diff_engine import compute_diff


def test_compute_diff_detects_corrigendum_and_changed_deadline():
    prev_notice = ExtractedNotice(
        regulator=RegulatorSource.SEBI,
        document_type="Circular",
        reference_number="SEBI/HO/MRD/2026/142",
        title="Margin Collection Circular",
        compliance_deadline="15 Dec 2026",
        summary="Original circular setting margin compliance deadline to 15 Dec 2026.",
        urgency=UrgencyLevel.HIGH,
    )
    curr_notice = ExtractedNotice(
        regulator=RegulatorSource.SEBI,
        document_type="Corrigendum",
        reference_number="SEBI/HO/MRD/2026/142",
        title="Corrigendum: Margin Collection Circular",
        compliance_deadline="31 Dec 2026",
        summary="Corrigendum extending compliance deadline till 31 Dec 2026.",
        urgency=UrgencyLevel.CRITICAL,
    )

    diff = compute_diff(
        current_text="Corrigendum\nCompliance deadline is extended till 31 Dec 2026.\nPenalty Rs. 1,00,000/day.",
        current_hash="hash2",
        current_notice=curr_notice,
        previous_text="Circular\nCompliance deadline is 15 Dec 2026.\nPenalty Rs. 50,000.",
        previous_hash="hash1",
        previous_notice=prev_notice,
    )

    assert diff.change_type == ChangeType.CORRIGENDUM
    assert "compliance_deadline" in diff.changed_fields
    assert "15 Dec 2026 -> 31 Dec 2026" in diff.diff_summary
    assert any("31 Dec 2026" in line for line in diff.added_lines)
    assert any("15 Dec 2026" in line for line in diff.removed_lines)
