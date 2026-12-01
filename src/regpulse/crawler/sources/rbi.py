from __future__ import annotations

import re

from regpulse.crawler.sources.base import BaseSourceConnector
from regpulse.models import RawListingItem, RegulatorSource


class RbiConnector(BaseSourceConnector):
    """Connector for RBI Notifications & Master Circulars (rbi.org.in)."""

    source = RegulatorSource.RBI
    portal_name = "RBI Notifications & Circulars"
    default_url = "https://www.rbi.org.in/Scripts/NotificationUser.aspx"
    wait_selector = "table.tablebg, table"

    def parse_listing_html(self, html: str, base_url: str) -> list[RawListingItem]:
        soup = self.soup(html)
        items: list[RawListingItem] = []

        current_date: str | None = None
        for row in soup.select("table tr"):
            date_header = row.select_one("td.tableheader, th.tableheader")
            if date_header:
                current_date = self.clean(date_header.get_text())
                continue

            link = row.find("a", class_=re.compile(r"link2|notice", re.I)) or row.find("a", href=True)
            if not link:
                continue
            raw_title = self.clean(link.get_text())
            if len(raw_title) < 8 or raw_title.lower() in {"pdf", "download", "home"}:
                continue

            item_url = self.resolve(base_url, link["href"])
            pdf_link = row.find("a", href=re.compile(r"\.pdf", re.I))
            pdf_url = self.resolve(base_url, pdf_link["href"]) if pdf_link else (
                item_url if ".pdf" in item_url.lower() else None
            )

            row_text = self.clean(row.get_text(" "))
            ref_match = re.search(
                r"(RBI/\d{4}-\d{2,4}/[A-Z0-9/\-_]{3,35}|DOR\.[A-Z0-9.\-/]{5,45})",
                row_text,
                re.I,
            )
            date_cell = row.select_one("td.date, td:first-child")
            row_date = current_date or (
                self.clean(date_cell.get_text()) if date_cell else None
            )

            items.append(
                RawListingItem(
                    source=self.source,
                    portal_name=self.portal_name,
                    portal_url=base_url,
                    item_url=item_url,
                    pdf_url=pdf_url,
                    raw_title=raw_title,
                    raw_date=row_date,
                    raw_reference=ref_match.group(1) if ref_match else None,
                    raw_snippet=row_text[:400],
                )
            )
        return items
