from __future__ import annotations

import re

from regpulse.crawler.sources.base import BaseSourceConnector
from regpulse.models import RawListingItem, RegulatorSource


class GstConnector(BaseSourceConnector):
    """Connector for CBIC / GST Central Tax Notifications & Circulars."""

    source = RegulatorSource.GST
    portal_name = "CBIC GST Notifications & Circulars"
    default_url = "https://taxinformation.cbic.gov.in/"
    wait_selector = "table, .notification-list"

    def parse_listing_html(self, html: str, base_url: str) -> list[RawListingItem]:
        soup = self.soup(html)
        items: list[RawListingItem] = []

        for row in soup.select("table tr, .notification-card"):
            links = row.find_all("a", href=True)
            if not links:
                continue
            pdf_link = next((a for a in links if ".pdf" in a["href"].lower()), None)
            main_link = links[0]
            raw_title = self.clean(main_link.get_text())
            if len(raw_title) < 6 and len(links) > 1:
                raw_title = self.clean(row.get_text(" "))[:180]
            if len(raw_title) < 6:
                continue

            row_text = self.clean(row.get_text(" "))
            ref_match = re.search(
                r"((?:Notification|Circular)\s+No\.?\s*\d+/\d{2,4}(?:[-–][A-Za-z0-9() ]+)?)",
                row_text,
                re.I,
            )
            date_match = re.search(r"\b(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})\b", row_text)

            item_url = self.resolve(base_url, main_link["href"])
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
                    raw_reference=self.clean(ref_match.group(1)) if ref_match else None,
                    raw_snippet=row_text[:400],
                )
            )
        return items
