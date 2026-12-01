from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
from typing import Any

import httpx

from regpulse.config import Settings
from regpulse.crawler.pdf_parser import extract_html_text, extract_pdf_text
from regpulse.models import FetchedDocument, RawListingItem
from regpulse.pipeline.dedupe import canonicalize_url, compute_simhash, sha256_bytes, sha256_text

logger = logging.getLogger(__name__)


class PlaywrightCrawler:
    """Manages Playwright Chromium lifecycle, session-aware PDF fetching, and HTML rendering with serverless httpx fallback."""

    def __init__(self, settings: Settings, asgi_app: Any | None = None) -> None:
        self.settings = settings
        self.asgi_app = asgi_app
        self._pw = None
        self._browser = None
        self._context = None
        self._use_httpx = False

    async def __aenter__(self) -> "PlaywrightCrawler":
        if os.environ.get("VERCEL") or os.environ.get("REGPULSE_CRAWLER_MODE") == "httpx":
            self._use_httpx = True
            return self
        try:
            from playwright.async_api import async_playwright

            self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(
                headless=self.settings.headless,
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            )
            self._context = await self._browser.new_context(
                user_agent=self.settings.user_agent,
                viewport={"width": 1366, "height": 900},
                locale="en-IN",
                timezone_id="Asia/Kolkata",
                ignore_https_errors=True,
            )
        except Exception as exc:
            logger.warning("Playwright unavailable (%s); falling back to httpx crawler", exc)
            self._use_httpx = True
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._context:
            await self._context.close()
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()

    @property
    def context(self):
        if not self._context:
            raise RuntimeError("Playwright browser context not initialized")
        return self._context

    async def new_page(self):
        page = await self.context.new_page()
        page.set_default_timeout(self.settings.crawl_timeout_ms)
        return page

    def _httpx_client(self, url: str) -> httpx.AsyncClient:
        if self.asgi_app is not None and url.startswith("http://mock-internal"):
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.asgi_app),
                base_url="http://mock-internal",
                follow_redirects=True,
                timeout=self.settings.crawl_timeout_ms / 1000.0,
            )
        return httpx.AsyncClient(
            follow_redirects=True,
            timeout=self.settings.crawl_timeout_ms / 1000.0,
            verify=False,
            headers={"User-Agent": self.settings.user_agent},
        )

    async def render_html(
        self,
        url: str,
        wait_selector: str | None = None,
        retries: int = 2,
    ) -> str:
        """Load a JS-heavy or badly built regulatory portal page and return rendered DOM HTML."""
        if self._use_httpx:
            target = f"{url}?ssr=1" if ("/mock-portals/sebi" in url and "?" not in url) else url
            async with self._httpx_client(target) as client:
                resp = await client.get(target)
                resp.raise_for_status()
                return resp.text

        last_err: Exception | None = None
        for attempt in range(retries + 1):
            page = await self.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded")
                if wait_selector:
                    await page.wait_for_selector(wait_selector, timeout=self.settings.crawl_timeout_ms)
                else:
                    await page.wait_for_load_state("networkidle", timeout=min(self.settings.crawl_timeout_ms, 8000))
                return await page.content()
            except Exception as exc:
                last_err = exc
                logger.warning("Attempt %d failed rendering %s: %s", attempt + 1, url, exc)
            finally:
                await page.close()
        raise RuntimeError(f"Failed to render {url}: {last_err}")

    async def fetch_bytes(self, url: str) -> tuple[bytes, str]:
        """Download PDF or HTML bytes using Playwright context cookies first, falling back to httpx."""
        if not self._use_httpx and self._context is not None:
            try:
                response = await self.context.request.get(
                    url,
                    timeout=self.settings.crawl_timeout_ms,
                    headers={"Accept": "application/pdf,text/html,application/xhtml+xml,*/*"},
                )
                if response.ok:
                    ct = response.headers.get("content-type", "application/octet-stream")
                    return await response.body(), ct
            except Exception as exc:
                logger.debug("Playwright request.get failed for %s (%s); trying httpx", url, exc)

        async with self._httpx_client(url) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            return resp.content, resp.headers.get("content-type", "application/octet-stream")

    async def fetch_document(self, item: RawListingItem) -> FetchedDocument:
        """Fetch an item's PDF (preferred) or detail HTML, parse text, and compute dedupe hashes."""
        target_url = item.pdf_url or item.item_url
        canonical = canonicalize_url(target_url)

        raw_bytes: bytes = b""
        content_type = "text/plain"
        extracted_text = ""
        page_count = 1
        pdf_local_path: str | None = None

        try:
            raw_bytes, content_type = await self.fetch_bytes(target_url)
        except Exception as exc:
            logger.warning("Could not fetch %s (%s); falling back to listing snippet", target_url, exc)
            fallback = f"{item.raw_title}\nReference: {item.raw_reference or ''}\nDate: {item.raw_date or ''}\n{item.raw_snippet}"
            raw_bytes = fallback.encode("utf-8")
            content_type = "text/plain"

        is_pdf = (
            "pdf" in content_type.lower()
            or target_url.lower().endswith(".pdf")
            or raw_bytes[:4] == b"%PDF"
        )

        if is_pdf:
            try:
                extracted_text, page_count = extract_pdf_text(raw_bytes)
            except Exception as exc:
                logger.warning("PDF parsing failed for %s: %s", target_url, exc)
                extracted_text = item.raw_snippet or item.raw_title
            if self.settings.download_pdfs:
                digest = hashlib.sha256(raw_bytes).hexdigest()[:16]
                dest = self.settings.data_dir / "pdfs" / f"{item.source.value.lower()}_{digest}.pdf"
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(raw_bytes)
                pdf_local_path = str(dest)
        elif "html" in content_type.lower() or b"<html" in raw_bytes[:512].lower():
            html = raw_bytes.decode("utf-8", errors="replace")
            extracted_text = extract_html_text(html)
            # Some detail pages embed a direct PDF link inside the detail HTML
            if not item.pdf_url:
                pdf_href = _find_embedded_pdf_link(html, target_url)
                if pdf_href:
                    try:
                        pdf_bytes, _ = await self.fetch_bytes(pdf_href)
                        if pdf_bytes[:4] == b"%PDF":
                            pdf_text, page_count = extract_pdf_text(pdf_bytes)
                            if len(pdf_text) > len(extracted_text):
                                extracted_text = pdf_text
                                raw_bytes = pdf_bytes
                                content_type = "application/pdf"
                                canonical = canonicalize_url(pdf_href)
                                if self.settings.download_pdfs:
                                    digest = hashlib.sha256(pdf_bytes).hexdigest()[:16]
                                    dest = self.settings.data_dir / "pdfs" / f"{item.source.value.lower()}_{digest}.pdf"
                                    dest.write_bytes(pdf_bytes)
                                    pdf_local_path = str(dest)
                    except Exception:
                        pass
        else:
            extracted_text = raw_bytes.decode("utf-8", errors="replace").strip()

        if not extracted_text:
            extracted_text = f"{item.raw_title}\n{item.raw_snippet}".strip()

        return FetchedDocument(
            item=item,
            canonical_url=canonical,
            content_type=content_type,
            raw_bytes_sha256=sha256_bytes(raw_bytes),
            text_sha256=sha256_text(extracted_text),
            simhash=compute_simhash(extracted_text),
            extracted_text=extracted_text,
            page_count=page_count,
            pdf_local_path=pdf_local_path,
        )


def _find_embedded_pdf_link(html: str, base_url: str) -> str | None:
    from urllib.parse import urljoin
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if ".pdf" in href.lower():
            return urljoin(base_url, href)
    for iframe in soup.find_all(["iframe", "embed"], src=True):
        src = iframe["src"].strip()
        if ".pdf" in src.lower():
            return urljoin(base_url, src)
    return None
