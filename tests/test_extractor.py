import json

import pytest

from regpulse.config import Settings
from regpulse.models import FetchedDocument, RawListingItem, RegulatorSource, UrgencyLevel
from regpulse.pipeline.dedupe import compute_simhash, sha256_bytes, sha256_text
from regpulse.pipeline.extractor import StructuredExtractor


def _sample_gst_doc() -> FetchedDocument:
    text = (
        "Ministry of Finance (CBIC) Notification No. 25/2026-Central Tax Dated: 01-12-2026.\n"
        "Under Rule 88D, GST registered persons must reconcile GSTR-2B ITC on or before 20 Dec 2026.\n"
        "Excess claim shall attract interest @ 18% p.a. and penalty. Chartered Accountants should verify client filings."
    )
    return FetchedDocument(
        item=RawListingItem(
            source=RegulatorSource.GST,
            portal_name="CBIC GST Portal",
            portal_url="https://taxinformation.cbic.gov.in/",
            item_url="https://taxinformation.cbic.gov.in/notif-25.pdf",
            pdf_url="https://taxinformation.cbic.gov.in/notif-25.pdf",
            raw_title="GSTR-2B IMS Mandatory Invoice Action",
        ),
        canonical_url="https://taxinformation.cbic.gov.in/notif-25.pdf",
        raw_bytes_sha256=sha256_bytes(text.encode()),
        text_sha256=sha256_text(text),
        simhash=compute_simhash(text),
        extracted_text=text,
    )


@pytest.mark.asyncio
async def test_heuristic_extractor_parses_indian_gst_notice():
    settings = Settings(llm_provider="heuristic")
    extractor = StructuredExtractor(settings)
    notice = await extractor.extract(_sample_gst_doc())

    assert notice.regulator == RegulatorSource.GST
    assert "25/2026" in notice.reference_number
    assert notice.compliance_deadline == "20 Dec 2026"
    assert "GST Registered Taxpayers" in notice.applicable_entities
    assert "penalty" in notice.penalty_or_impact.lower()
    assert notice.urgency in {UrgencyLevel.HIGH, UrgencyLevel.CRITICAL}
    assert notice.extraction_method == "heuristic"


def test_llm_json_schema_validation():
    settings = Settings(llm_provider="heuristic")
    extractor = StructuredExtractor(settings)
    doc = _sample_gst_doc()
    payload = json.dumps(
        {
            "regulator": "GST",
            "document_type": "Central Tax Notification",
            "reference_number": "Notification No. 25/2026-Central Tax",
            "title": "GSTR-2B IMS Mandatory Invoice Action",
            "published_date": "01-12-2026",
            "effective_date": "Immediate",
            "compliance_deadline": "20 Dec 2026",
            "applicable_entities": ["GST Registered Taxpayers", "Chartered Accountants"],
            "penalty_or_impact": "18% p.a. interest + Rule 88D penalty",
            "action_items": ["Verify client GSTR-2B IMS actions before GSTR-3B filing"],
            "summary": "CBIC mandates IMS reconciliation before GSTR-3B filing.",
            "key_clauses": ["Rule 88D"],
            "tags": ["gst", "gstr-2b", "itc"],
            "urgency": "HIGH",
            "confidence": 0.94,
        }
    )
    validated = extractor._validate_llm_json(payload, doc)
    assert validated.extraction_method == "llm"
    assert validated.confidence == 0.94
    assert validated.urgency == UrgencyLevel.HIGH
