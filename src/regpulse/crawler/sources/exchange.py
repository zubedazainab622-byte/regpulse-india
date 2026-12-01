from __future__ import annotations

import re

from regpulse.crawler.sources.base import BaseSourceConnector
from regpulse.models import RawListingItem, RegulatorSource


class ExchangeConnector(BaseSourceConnector):
    """Connector for BSE / NSE Exchange Filings & Trading Notices."""

    source = RegulatorSource.EXCHANGE
    portal_name = "BSE / NSE Exchange Filings & Notices"
    default_url = "https://www.bseindia.com/markets/MarketInfo/NoticesCirculars.aspx"
    wait_selector = "table, .filing-row"

    def parse_listing_html(self, html: str, base_url: str) -> list[RawListingItem]:
        soup = self.soup(html)
        items: list[RawListingItem] = []

        for row in soup.select("table tr, .filing-row"):
            link = row.find("a", href=True)
            if not link:
                continue
            raw_title = self.clean(link.get_text())
            if len(raw_title) < 6:
                continue

            row_text = self.clean(row.get_text(" "))
            ref_match = re.search(
                r"(Notice\s*No\.?\s*\d{8}-\d+|NSE/[A-Z]+/\d+|BSE/[A-Z]+/\d+)",
                row_text,
                re.I,
            )
            date_match = re.search(r"\b(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})\b", row_text)
            pdf_link = row.find("a", href=re.compile(r"\.pdf", re.I))

            item_url = self.resolve(base_url, link["href"])
            pdf_url = self.resolve(base_url, pdf_link["href"]) if pdf_link else (
                item_url if ".pdf" in item_url.lower() else None
            )

            items.append(
                RawListingItem(
                    source=self.source,
                    portal_name=self.portal_name,
                    portal_url=base_url,
                    item_url=item_url,
                    pdf_url=pdf_url,
                    raw_title=raw_title,
                    raw_date=date_match.group(1) if date_match else None,
                    raw_reference=ref_match.group(1) if ref_match else None,
                    raw_snippet=row_text[:400],
                )
            )
        return items
