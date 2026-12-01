from __future__ import annotations

from abc import ABC, abstractmethod
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from regpulse.crawler.browser import PlaywrightCrawler
from regpulse.models import RawListingItem, RegulatorSource


class BaseSourceConnector(ABC):
    """Abstract connector for a messy Indian regulatory portal."""

    source: RegulatorSource
    portal_name: str
    default_url: str
    wait_selector: str | None = None

    def __init__(self, portal_url: str | None = None, max_items: int = 15) -> None:
        self.portal_url = portal_url or self.default_url
        self.max_items = max_items

    async def discover(self, crawler: PlaywrightCrawler) -> list[RawListingItem]:
        html = await crawler.render_html(
            self.portal_url, wait_selector=self.wait_selector
        )
        return self.parse_listing_html(html, self.portal_url)[: self.max_items]

    @abstractmethod
    def parse_listing_html(self, html: str, base_url: str) -> list[RawListingItem]:
        """Parse portal HTML (after JS rendering) into normalized RawListingItem records."""

    @staticmethod
    def resolve(base_url: str, href: str | None) -> str:
        if not href:
            return base_url
        return urljoin(base_url, href.strip())

    @staticmethod
    def clean(text: str | None) -> str:
        return " ".join((text or "").split())

    @staticmethod
    def soup(html: str) -> BeautifulSoup:
        return BeautifulSoup(html, "lxml")
