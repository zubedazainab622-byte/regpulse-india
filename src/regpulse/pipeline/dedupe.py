from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from regpulse.models import FetchedDocument, RegulatorSource
from regpulse.storage.db import Database

_TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "jsessionid",
    "phpsessid",
    "sid",
    "_t",
}


def canonicalize_url(url: str) -> str:
    """Strip volatile session/tracking query parameters and fragments."""
    parsed = urlparse(url.strip())
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS
    ]
    query_pairs.sort()
    clean_path = re.sub(r"/+", "/", parsed.path or "/")
    if clean_path != "/" and clean_path.endswith("/"):
        clean_path = clean_path.rstrip("/")
    return urlunparse(
        (
            parsed.scheme.lower() or "https",
            parsed.netloc.lower(),
            clean_path,
            "",
            urlencode(query_pairs),
            "",
        )
    )


def normalize_reference_number(ref: str | None) -> str:
    """Normalize circular/order/tender reference numbers for cross-mirror matching."""
    if not ref:
        return ""
    cleaned = re.sub(r"\s+", "", ref.upper())
    cleaned = re.sub(r"[^A-Z0-9/\-_]", "", cleaned)
    return cleaned


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text).strip().lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def compute_simhash(text: str) -> str:
    """Compute a 64-bit SimHash hex digest over 3-word shingles for near-duplicate detection."""
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    if not tokens:
        return "0" * 16
    shingles = (
        [" ".join(tokens[i : i + 3]) for i in range(len(tokens) - 2)]
        if len(tokens) >= 3
        else tokens
    )
    weights = [0] * 64
    for shingle in shingles:
        digest = hashlib.md5(shingle.encode("utf-8")).digest()
        val = int.from_bytes(digest[:8], "big")
        for bit in range(64):
            if (val >> bit) & 1:
                weights[bit] += 1
            else:
                weights[bit] -= 1
    fingerprint = 0
    for bit in range(64):
        if weights[bit] > 0:
            fingerprint |= 1 << bit
    return f"{fingerprint:016x}"


def hamming_distance(hex_a: str, hex_b: str) -> int:
    return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()


def make_dedupe_key(
    source: RegulatorSource,
    reference_number: str | None,
    canonical_url: str,
) -> str:
    """Stable identity key so amendments to the same circular/order/tender group together."""
    norm_ref = normalize_reference_number(reference_number)
    if norm_ref and len(norm_ref) >= 5:
        return f"{source.value}:REF:{norm_ref}"
    url_hash = hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()[:20]
    return f"{source.value}:URL:{url_hash}"


class DedupeDecision:
    def __init__(
        self,
        action: str,  # "NEW" | "UPDATED" | "SKIP_EXACT" | "SKIP_NEAR_DUP"
        dedupe_key: str,
        reason: str,
        previous_state: dict | None = None,
    ) -> None:
        self.action = action
        self.dedupe_key = dedupe_key
        self.reason = reason
        self.previous_state = previous_state


def evaluate_dedupe(db: Database, doc: FetchedDocument) -> DedupeDecision:
    """Determine whether a fetched document is new, an update/corrigendum, or a duplicate."""
    dedupe_key = make_dedupe_key(
        doc.item.source, doc.item.raw_reference, doc.canonical_url
    )

    # 1. Check same logical document identity (same ref number or same canonical URL)
    existing = db.get_document_state(dedupe_key)
    if existing:
        if (
            existing["raw_bytes_sha256"] == doc.raw_bytes_sha256
            or existing["text_sha256"] == doc.text_sha256
        ):
            return DedupeDecision(
                action="SKIP_EXACT",
                dedupe_key=dedupe_key,
                reason="Exact byte/text hash match with tracked document",
                previous_state=existing,
            )
        return DedupeDecision(
            action="UPDATED",
            dedupe_key=dedupe_key,
            reason="Content changed for existing reference/URL (possible amendment or corrigendum)",
            previous_state=existing,
        )

    # 2. Exact hash match under a different mirror URL (e.g. SEBI/BSE cross-posting)
    hash_match = db.find_document_by_hash(doc.raw_bytes_sha256, doc.text_sha256)
    if hash_match:
        return DedupeDecision(
            action="SKIP_EXACT",
            dedupe_key=dedupe_key,
            reason=f"Cross-portal duplicate of {hash_match['dedupe_key']}",
            previous_state=hash_match,
        )

    # 3. Near-duplicate SimHash check within the same regulator (<= 2 bits difference)
    for other_key, other_simhash in db.list_simhashes_for_source(doc.item.source):
        if hamming_distance(doc.simhash, other_simhash) <= 2:
            return DedupeDecision(
                action="SKIP_NEAR_DUP",
                dedupe_key=dedupe_key,
                reason=f"Near-duplicate SimHash match with {other_key}",
            )

    return DedupeDecision(
        action="NEW",
        dedupe_key=dedupe_key,
        reason="New regulatory document",
    )
