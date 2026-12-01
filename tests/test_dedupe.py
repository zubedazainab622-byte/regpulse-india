from pathlib import Path

from regpulse.models import ExtractedNotice, FetchedDocument, RawListingItem, RegulatorSource
from regpulse.pipeline.dedupe import (
    canonicalize_url,
    compute_simhash,
    evaluate_dedupe,
    hamming_distance,
    make_dedupe_key,
    sha256_bytes,
    sha256_text,
)
from regpulse.storage.db import Database


def _make_doc(
    url: str = "https://www.sebi.gov.in/cir/142.pdf",
    ref: str | None = "SEBI/HO/MRD/2026/142",
    text: str = "Stock brokers must collect upfront margin from clients before trade execution.",
    raw: bytes | None = None,
) -> FetchedDocument:
    raw_bytes = raw if raw is not None else text.encode("utf-8")
    return FetchedDocument(
        item=RawListingItem(
            source=RegulatorSource.SEBI,
            portal_name="SEBI",
            portal_url="https://www.sebi.gov.in",
            item_url=url,
            pdf_url=url,
            raw_title="SEBI Margin Circular",
            raw_reference=ref,
        ),
        canonical_url=canonicalize_url(url),
        raw_bytes_sha256=sha256_bytes(raw_bytes),
        text_sha256=sha256_text(text),
        simhash=compute_simhash(text),
        extracted_text=text,
    )


def test_canonicalize_url_strips_tracking_and_trailing_slash():
    u1 = "https://SEBI.gov.in/cir/142.pdf/?utm_source=mirror&jsessionid=abc#top"
    u2 = "https://sebi.gov.in/cir/142.pdf"
    assert canonicalize_url(u1) == canonicalize_url(u2)


def test_simhash_near_duplicate_detection():
    base = (
        "Reserve Bank of India directs all Scheduled Commercial Banks and NBFCs "
        "to submit quarterly liquidity risk reports by the 15th of next month."
    )
    minor_edit = (
        "Reserve Bank of India directs all Scheduled Commercial Banks and NBFCs "
        "to submit quarterly liquidity risk reports by the 16th of next month."
    )
    unrelated = (
        "Maharashtra State Finance Department invites e-tenders for cloud GST analytics "
        "with earnest money deposit of five lakh rupees via e-BG."
    )
    dist_near = hamming_distance(compute_simhash(base), compute_simhash(minor_edit))
    dist_far = hamming_distance(compute_simhash(base), compute_simhash(unrelated))
    assert dist_near <= 10
    assert dist_near < dist_far


def test_dedupe_skips_exact_and_detects_corrigendum_update(tmp_path: Path):
    db = Database(tmp_path / "test.db")
    doc1 = _make_doc()
    d1 = evaluate_dedupe(db, doc1)
    assert d1.action == "NEW"

    notice = ExtractedNotice(
        regulator=RegulatorSource.SEBI,
        document_type="Circular",
        reference_number="SEBI/HO/MRD/2026/142",
        title="SEBI Margin Circular",
        summary="Stock brokers must collect upfront margin before trade execution.",
    )
    db.upsert_document_state(
        dedupe_key=d1.dedupe_key,
        source=RegulatorSource.SEBI,
        canonical_url=doc1.canonical_url,
        reference_number=notice.reference_number,
        raw_bytes_sha256=doc1.raw_bytes_sha256,
        text_sha256=doc1.text_sha256,
        simhash=doc1.simhash,
        last_text=doc1.extracted_text,
        notice=notice,
    )

    # Mirror URL with identical content -> SKIP_EXACT
    mirror = _make_doc(url="https://www.sebi.gov.in/cir/142.pdf?utm_source=mirror")
    assert evaluate_dedupe(db, mirror).action == "SKIP_EXACT"

    # Same ref with revised deadline -> UPDATED
    revised = _make_doc(
        text="Corrigendum: Stock brokers must collect upfront margin; deadline extended till 31 Dec 2026."
    )
    d2 = evaluate_dedupe(db, revised)
    assert d2.action == "UPDATED"
    assert d2.dedupe_key == make_dedupe_key(
        RegulatorSource.SEBI, "SEBI/HO/MRD/2026/142", revised.canonical_url
    )
