from __future__ import annotations

import io
import re
from bs4 import BeautifulSoup
from pypdf import PdfReader


def clean_regulatory_text(text: str) -> str:
    """Normalize messy PDF/HTML text from Indian regulatory portals."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Rejoin soft-hyphenated words across line breaks
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    # Collapse excessive spaces while keeping paragraph breaks
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    # Drop pure page-number noise lines like "Page 1 of 4" or "- 2 -"
    cleaned_lines: list[str] = []
    for line in lines:
        if re.fullmatch(r"(?:Page\s+\d+(?:\s+of\s+\d+)?|-\s*\d+\s*-)", line, re.I):
            continue
        cleaned_lines.append(line)
    normalized = "\n".join(cleaned_lines)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def extract_pdf_text(pdf_bytes: bytes) -> tuple[str, int]:
    """Extract text and page count from raw PDF bytes."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages_text: list[str] = []
    for page in reader.pages:
        raw = page.extract_text() or ""
        if raw.strip():
            pages_text.append(raw)
    combined = "\n\n".join(pages_text)
    return clean_regulatory_text(combined), len(reader.pages)


def extract_html_text(html: str) -> str:
    """Extract readable body text from an HTML circular or notice page."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    return clean_regulatory_text(text)
