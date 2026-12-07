"""huntline-oss package."""

from huntline._version import __version__
from huntline.application.service import HuntlineService
from huntline.domain.entities import (
    OpportunityDomain,
    QualifiedOpportunity,
    RawOpportunity,
    SearchCriteria,
    VerificationResult,
    WatchDelivery,
    WatchRecord,
)
from huntline.domain.pipeline import canonical_opportunity_hash, qualify_opportunities
from huntline.domain.ports import SourceConnector
from huntline.infrastructure.config.settings import HuntlineSettings
from huntline.infrastructure.connectors import (
    A2ARegistryConnector,
    GitHubIssuesConnector,
    JSONAPIConnector,
    RSSFeedConnector,
    StaticListConnector,
)
from huntline.infrastructure.persistence import (
    HuntlineStore,
    PostgresHuntlineStore,
    create_huntline_store,
)
from huntline.interfaces.app import create_app, create_app_from_env
from huntline.interfaces.container import build_container

__all__ = [
    "__version__",
    "A2ARegistryConnector",
    "GitHubIssuesConnector",
    "HuntlineService",
    "HuntlineSettings",
    "HuntlineStore",
    "JSONAPIConnector",
    "OpportunityDomain",
    "PostgresHuntlineStore",
    "QualifiedOpportunity",
    "RSSFeedConnector",
    "RawOpportunity",
    "SearchCriteria",
    "SourceConnector",
    "StaticListConnector",
    "VerificationResult",
    "WatchDelivery",
    "WatchRecord",
    "build_container",
    "canonical_opportunity_hash",
    "create_app",
    "create_app_from_env",
    "create_huntline_store",
    "qualify_opportunities",
]
