from __future__ import annotations

import re

from regpulse.crawler.sources.base import BaseSourceConnector
from regpulse.models import RawListingItem, RegulatorSource


class SebiConnector(BaseSourceConnector):
    """Connector for SEBI Circulars & Adjudication Orders (sebi.gov.in)."""

    source = RegulatorSource.SEBI
    portal_name = "SEBI Legal / Circulars & Orders"
    default_url = "https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=1&ssid=7&smid=0"
    wait_selector = "table, .list_item, .fixed-table-body"

    def parse_listing_html(self, html: str, base_url: str) -> list[RawListingItem]:
        soup = self.soup(html)
        items: list[RawListingItem] = []

        # SEBI uses messy DataTables / table#sample_1 rows: [Date, Title/Link, Department/Ref]
        for row in soup.select("table tr"):
            cells = row.find_all("td")
            if len(cells) < 2:
                continue
            link = row.find("a", href=True)
            if not link:
                continue

            raw_title = self.clean(link.get_text())
            if len(raw_title) < 6:
                continue

            href = link["href"]
            item_url = self.resolve(base_url, href)
            pdf_link = row.find("a", href=re.compile(r"\.pdf", re.I))
            pdf_url = self.resolve(base_url, pdf_link["href"]) if pdf_link else (
                item_url if ".pdf" in item_url.lower() else None
            )

            date_text = self.clean(cells[0].get_text())
            row_text = self.clean(row.get_text(" "))
            ref_match = re.search(r"(SEBI/[A-Z0-9/\-_]{5,60}|Order/\w+/\d{4}-\d{2}/\d+)", row_text, re.I)
            raw_ref = ref_match.group(1) if ref_match else None

            items.append(
                RawListingItem(
                    source=self.source,
                    portal_name=self.portal_name,
                    portal_url=base_url,
                    item_url=item_url,
                    pdf_url=pdf_url,
                    raw_title=raw_title,
                    raw_date=date_text or None,
                    raw_reference=raw_ref,
                    raw_snippet=row_text[:400],
                )
            )
        return items
