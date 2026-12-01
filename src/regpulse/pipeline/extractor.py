from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx
from pydantic import ValidationError

from regpulse.config import Settings
from regpulse.models import (
    ExtractedNotice,
    FetchedDocument,
    RegulatorSource,
    UrgencyLevel,
)

logger = logging.getLogger(__name__)

_EXTRACTION_SYSTEM_PROMPT = """You are an expert Indian regulatory compliance analyst serving Chartered Accountants, compliance consultants, and stock brokers.
Extract structured metadata from the provided Indian regulatory document (SEBI, RBI, GST/CBIC, Exchange filing, or State Tender).
Return ONLY valid JSON matching this exact schema:
{
  "regulator": "SEBI" | "RBI" | "GST" | "EXCHANGE" | "TENDER",
  "document_type": string,
  "reference_number": string,
  "title": string,
  "published_date": string | null,
  "effective_date": string | null,
  "compliance_deadline": string | null,
  "applicable_entities": string[],
  "penalty_or_impact": string,
  "action_items": string[],
  "summary": string,
  "key_clauses": string[],
  "tags": string[],
  "urgency": "CRITICAL" | "HIGH" | "MEDIUM" | "LOW",
  "confidence": number
}
Be concrete about Indian compliance impact, due dates, penalties, and applicability."""


class StructuredExtractor:
    """Extracts structured regulatory notices using LLM + Pydantic schema validation with deterministic fallback."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _active_provider(self) -> str:
        if self.settings.llm_provider == "heuristic":
            return "heuristic"
        if self.settings.llm_provider == "openai" and self.settings.openai_api_key:
            return "openai"
        if self.settings.llm_provider == "gemini" and self.settings.gemini_api_key:
            return "gemini"
        if self.settings.llm_provider == "auto":
            if self.settings.openai_api_key:
                return "openai"
            if self.settings.gemini_api_key:
                return "gemini"
        return "heuristic"

    async def extract(self, doc: FetchedDocument) -> ExtractedNotice:
        provider = self._active_provider()
        if provider == "openai":
            try:
                return await self._extract_via_openai(doc)
            except Exception as exc:
                logger.warning("OpenAI extraction failed (%s); falling back to heuristic", exc)
        elif provider == "gemini":
            try:
                return await self._extract_via_gemini(doc)
            except Exception as exc:
                logger.warning("Gemini extraction failed (%s); falling back to heuristic", exc)
        return self.extract_heuristic(doc)

    async def _extract_via_openai(self, doc: FetchedDocument) -> ExtractedNotice:
        url = f"{self.settings.openai_base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.openai_api_key}",
            "Content-Type": "application/json",
        }
        user_prompt = self._build_user_prompt(doc)
        messages: list[dict[str, str]] = [
            {"role": "system", "content": _EXTRACTION_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        last_err: Exception | None = None
        async with httpx.AsyncClient(timeout=45.0) as client:
            for attempt in range(2):
                resp = await client.post(
                    url,
                    headers=headers,
                    json={
                        "model": self.settings.openai_model,
                        "temperature": 0.1,
                        "response_format": {"type": "json_object"},
                        "messages": messages,
                    },
                )
                resp.raise_for_status()
                raw_json = resp.json()["choices"][0]["message"]["content"]
                try:
                    return self._validate_llm_json(raw_json, doc)
                except (ValidationError, json.JSONDecodeError, KeyError) as exc:
                    last_err = exc
                    messages.append({"role": "assistant", "content": raw_json})
                    messages.append(
                        {
                            "role": "user",
                            "content": f"Schema validation failed with error: {exc}. Return corrected JSON only.",
                        }
                    )
        raise RuntimeError(f"OpenAI schema validation failed after retries: {last_err}")

    async def _extract_via_gemini(self, doc: FetchedDocument) -> ExtractedNotice:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_model}:generateContent?key={self.settings.gemini_api_key}"
        )
        prompt = f"{_EXTRACTION_SYSTEM_PROMPT}\n\n{self._build_user_prompt(doc)}"
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                url,
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "temperature": 0.1,
                        "responseMimeType": "application/json",
                    },
                },
            )
            resp.raise_for_status()
            raw_json = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            return self._validate_llm_json(raw_json, doc)

    def _build_user_prompt(self, doc: FetchedDocument) -> str:
        snippet = doc.extracted_text[:8000]
        return (
            f"Source: {doc.item.source.value}\n"
            f"Portal: {doc.item.portal_name}\n"
            f"Listing Title: {doc.item.raw_title}\n"
            f"Listing Reference: {doc.item.raw_reference or 'Unknown'}\n"
            f"Listing Date: {doc.item.raw_date or 'Unknown'}\n"
            f"Document Text:\n{snippet}"
        )

    def _validate_llm_json(self, raw_json: str, doc: FetchedDocument) -> ExtractedNotice:
        cleaned = raw_json.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.S)
        data: dict[str, Any] = json.loads(cleaned)
        data.setdefault("regulator", doc.item.source.value)
        data["extraction_method"] = "llm"
        return ExtractedNotice.model_validate(data)

    # ------------------------------------------------------------------
    # Deterministic Indian-regulatory heuristic extractor (zero-API fallback)
    # ------------------------------------------------------------------
    def extract_heuristic(self, doc: FetchedDocument) -> ExtractedNotice:
        text = doc.extracted_text
        item = doc.item
        source = item.source

        ref_no = item.raw_reference or _extract_reference_number(text, source) or f"{source.value}-NOTICE"
        doc_type = _infer_document_type(source, item.raw_title, text)
        published_date = item.raw_date or _extract_first_date(text)
        effective_date = _extract_labeled_date(
            text,
            r"(?:effective\s+from|with\s+effect\s+from|w\.e\.f\.?|comes?\s+into\s+force\s+(?:on|with))",
        )
        deadline = _extract_labeled_date(
            text,
            r"(?:on\s+or\s+before|last\s+date|due\s+date|bid\s+submission\s+end\s+date|timeline\s+extended|comply\s+by|deadline)",
        )
        entities = _infer_applicable_entities(source, text)
        penalty = _extract_penalty_or_impact(text)
        clauses = _extract_key_clauses(text)
        tags = _extract_tags(source, text, item.raw_title)
        urgency = _infer_urgency(text, item.raw_title, deadline, penalty)
        action_items = _build_action_items(source, doc_type, deadline, entities, text)

        sentences = [
            s.strip()
            for s in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text))
            if len(s.strip()) > 30
        ]
        summary_body = " ".join(sentences[:2]) if sentences else item.raw_title
        if len(summary_body) > 650:
            summary_body = summary_body[:647] + "..."

        return ExtractedNotice(
            regulator=source,
            document_type=doc_type,
            reference_number=ref_no,
            title=item.raw_title[:280],
            published_date=published_date,
            effective_date=effective_date,
            compliance_deadline=deadline,
            applicable_entities=entities,
            penalty_or_impact=penalty,
            action_items=action_items,
            summary=summary_body,
            key_clauses=clauses,
            tags=tags,
            urgency=urgency,
            extraction_method="heuristic",
            confidence=0.82 if ref_no != f"{source.value}-NOTICE" else 0.68,
        )


def _extract_reference_number(text: str, source: RegulatorSource) -> str | None:
    patterns = [
        r"\b(SEBI/[A-Z0-9/\-_]{6,60})",
        r"\b(RBI/\d{4}-\d{2,4}/[A-Z0-9/\-_]{3,30})",
        r"\b(DOR\.[A-Z0-9.\-/]{5,45})",
        r"\b(Notification\s+No\.?\s*\d+/\d{4}\s*[-–]\s*Central\s+Tax(?:\s*\(Rate\))?)",
        r"\b(Circular\s+No\.?\s*\d+/\d{2}/\d{4}-GST)",
        r"\b(Tender\s*(?:ID|Ref(?:erence)?\s*No\.?)[:\s]*[A-Z0-9/\-_]{5,40})",
        r"\b(L\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})",  # CIN
        r"\b(?:Ref|Circular|Order|Notice)\s*(?:No\.?|#)\s*[:\-]?\s*([A-Z0-9/\-_]{4,45})",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.I)
        if m:
            return " ".join(m.group(1).split())
    return None


def _extract_first_date(text: str) -> str | None:
    m = re.search(
        r"\b(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*[,\s]+\d{4}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4})\b",
        text,
        re.I,
    )
    return m.group(1).strip() if m else None


def _extract_labeled_date(text: str, label_regex: str) -> str | None:
    date_token = (
        r"(immediate(?:\s+effect|ly)?|"
        r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|"
        r"\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*[,\s]+\d{4}|"
        r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4})"
    )
    connector = (
        r"(?:[\s:,-]*(?:is|are)?[\s:,-]*(?:extended\s+(?:from\s+\S+\s+to|till|to|upto)|"
        r"revised\s+to|till|to|upto|by)?)?[\s:,-]*"
    )
    pattern = label_regex + connector + date_token
    m = re.search(pattern, text, re.I)
    return " ".join(m.group(1).split()) if m else None


def _infer_document_type(source: RegulatorSource, title: str, text: str) -> str:
    combined = f"{title} {text[:800]}".lower()
    if "corrigendum" in combined:
        return "Corrigendum"
    if "adjudication order" in combined or "adjudicating officer" in combined:
        return "Adjudication Order"
    if "master circular" in combined or "master direction" in combined:
        return "Master Direction / Circular"
    mapping = {
        RegulatorSource.SEBI: "SEBI Circular / Order",
        RegulatorSource.RBI: "RBI Circular / Notification",
        RegulatorSource.GST: "GST Notification / Circular",
        RegulatorSource.EXCHANGE: "Exchange Filing / Notice",
        RegulatorSource.TENDER: "State Tender Notice",
    }
    return mapping[source]


def _infer_applicable_entities(source: RegulatorSource, text: str) -> list[str]:
    candidates = [
        ("Stock Brokers", r"\bstock\s+brokers?\b|\btrading\s+members?\b"),
        ("Clearing Members", r"\bclearing\s+members?\b"),
        ("Depository Participants", r"\bdepository\s+participants?\b"),
        ("Portfolio Managers / AIFs", r"\bportfolio\s+managers?\b|\bAIFs?\b"),
        ("Mutual Funds / AMCs", r"\bmutual\s+funds?\b|\bAMCs?\b"),
        ("Listed Companies", r"\blisted\s+entit(?:y|ies)\b|\blisted\s+compan(?:y|ies)\b"),
        ("Scheduled Commercial Banks", r"\bscheduled\s+commercial\s+banks?\b|\bbanks?\b"),
        ("NBFCs", r"\bNBFCs?\b|\bnon-banking\s+financial\b"),
        ("Payment Aggregators", r"\bpayment\s+aggregators?\b|\bPPI\b"),
        ("GST Registered Taxpayers", r"\bregistered\s+persons?\b|\btaxpayers?\b|\bGSTIN\b"),
        ("E-Commerce Operators", r"\be-commerce\s+operators?\b|\bECOs?\b"),
        ("Chartered Accountants / Auditors", r"\bchartered\s+accountants?\b|\bstatutory\s+auditors?\b"),
        ("Registered Bidders / Vendors", r"\bbidders?\b|\bcontractors?\b|\btenderers?\b"),
    ]
    found = [label for label, pat in candidates if re.search(pat, text, re.I)]
    if not found:
        defaults = {
            RegulatorSource.SEBI: ["SEBI Registered Intermediaries", "Listed Entities"],
            RegulatorSource.RBI: ["Regulated Entities (Banks / NBFCs)"],
            RegulatorSource.GST: ["GST Registered Taxpayers", "Tax Practitioners"],
            RegulatorSource.EXCHANGE: ["Listed Companies", "Trading Members"],
            RegulatorSource.TENDER: ["Empanelled Bidders / Vendors"],
        }
        return defaults[source]
    return found[:5]


def _extract_penalty_or_impact(text: str) -> str:
    for line in text.splitlines():
        clean = " ".join(line.split())
        if re.search(
            r"(?:\bpenalty\b|\bfine\b|\bdisgorgement\b|\bdebar(?:red|ment)?\b|\bsuspend(?:ed|sion)?\b|\binterest\s+@|\blate\s+fee\b|\bemd\b|\bearnest\s+money\b|₹|\brs\.?\s*\d|\binr\s*\d)",
            clean,
            re.I,
        ):
            return clean[:240]
    return "Mandatory compliance update; review applicability for client portfolios."


def _extract_key_clauses(text: str) -> list[str]:
    matches = re.findall(
        r"\b((?:Section|Regulation|Rule|Clause|Para|Paragraph|Circular\s+No\.?)\s+[0-9A-Za-z().\-/]+)",
        text,
        re.I,
    )
    deduped: list[str] = []
    seen: set[str] = set()
    for m in matches:
        norm = " ".join(m.split())
        if norm.lower() not in seen:
            seen.add(norm.lower())
            deduped.append(norm)
    return deduped[:6]


def _extract_tags(source: RegulatorSource, text: str, title: str) -> list[str]:
    combined = f"{title} {text}".lower()
    keywords = [
        "kyc",
        "aml",
        "margin",
        "settlement",
        "gstr-2b",
        "gstr-3b",
        "itc",
        "e-invoice",
        "tds",
        "nbfc",
        "fema",
        "lodr",
        "insider-trading",
        "corrigendum",
        "penalty",
        "emd",
        "cybersecurity",
    ]
    tags = [source.value.lower()]
    for kw in keywords:
        if kw.replace("-", " ") in combined or kw in combined:
            tags.append(kw)
    return tags[:8]


def _infer_urgency(
    text: str, title: str, deadline: str | None, penalty: str
) -> UrgencyLevel:
    combined = f"{title} {text[:1500]}".lower()
    if any(
        w in combined
        for w in (
            "immediate effect",
            "with immediate effect",
            "debar",
            "suspend",
            "crore",
            "adjudication order",
            "corrigendum",
            "show cause",
        )
    ):
        return UrgencyLevel.CRITICAL if ("debar" in combined or "immediate" in combined or "crore" in combined) else UrgencyLevel.HIGH
    if deadline or "penalty" in penalty.lower() or "amendment" in combined:
        return UrgencyLevel.HIGH
    return UrgencyLevel.MEDIUM


def _build_action_items(
    source: RegulatorSource,
    doc_type: str,
    deadline: str | None,
    entities: list[str],
    text: str,
) -> list[str]:
    items: list[str] = []
    if deadline:
        items.append(f"Track compliance / submission deadline: {deadline}.")
    if "corrigendum" in doc_type.lower():
        items.append("Compare revised clauses against prior circular/tender before client filing or bid submission.")
    if source == RegulatorSource.GST:
        items.append("Update GST reconciliation rules / client advisory notes and check ERP/Tally tax configuration.")
    elif source == RegulatorSource.SEBI:
        items.append("Review RMS/compliance checklist for impacted intermediaries and circulate internal compliance memo.")
    elif source == RegulatorSource.RBI:
        items.append("Assess impact on RBI statutory reporting, KYC/AML controls, or NBFC/bank exposure norms.")
    elif source == RegulatorSource.EXCHANGE:
        items.append("Verify corporate action / LODR disclosure timelines and alert institutional/retail desk.")
    elif source == RegulatorSource.TENDER:
        items.append("Validate EMD, technical eligibility changes, and revised bid submission window.")
    if entities:
        items.append(f"Confirm applicability across client segment(s): {', '.join(entities[:3])}.")
    return items[:4]
