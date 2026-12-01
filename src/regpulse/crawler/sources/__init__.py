from __future__ import annotations

from regpulse.crawler.sources.base import BaseSourceConnector
from regpulse.crawler.sources.exchange import ExchangeConnector
from regpulse.crawler.sources.gst import GstConnector
from regpulse.crawler.sources.rbi import RbiConnector
from regpulse.crawler.sources.sebi import SebiConnector
from regpulse.crawler.sources.tenders import StateTenderConnector
from regpulse.models import RegulatorSource

CONNECTOR_REGISTRY: dict[RegulatorSource, type[BaseSourceConnector]] = {
    RegulatorSource.SEBI: SebiConnector,
    RegulatorSource.RBI: RbiConnector,
    RegulatorSource.GST: GstConnector,
    RegulatorSource.EXCHANGE: ExchangeConnector,
    RegulatorSource.TENDER: StateTenderConnector,
}


def build_connectors(
    url_overrides: dict[RegulatorSource, str] | None = None,
    sources: list[RegulatorSource] | None = None,
    max_items: int = 15,
) -> list[BaseSourceConnector]:
    overrides = url_overrides or {}
    selected = sources or list(RegulatorSource)
    return [
        CONNECTOR_REGISTRY[src](portal_url=overrides.get(src), max_items=max_items)
        for src in selected
    ]


__all__ = [
    "BaseSourceConnector",
    "CONNECTOR_REGISTRY",
    "ExchangeConnector",
    "GstConnector",
    "RbiConnector",
    "SebiConnector",
    "StateTenderConnector",
    "build_connectors",
]
