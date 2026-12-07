"""Connector implementations for huntline-oss."""

from huntline.infrastructure.connectors.a2a_registry_connector import A2ARegistryConnector
from huntline.infrastructure.connectors.github_connector import GitHubIssuesConnector
from huntline.infrastructure.connectors.json_api_connector import JSONAPIConnector
from huntline.infrastructure.connectors.rss_connector import RSSFeedConnector
from huntline.infrastructure.connectors.static_connector import StaticListConnector

__all__ = [
    "A2ARegistryConnector",
    "GitHubIssuesConnector",
    "JSONAPIConnector",
    "RSSFeedConnector",
    "StaticListConnector",
]
