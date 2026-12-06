"""Pure domain layer exports for huntline-oss."""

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
from huntline.domain.ports import (
    AlertDispatcher,
    HuntlineRepository,
    ProbeOutcome,
    SourceConnector,
    TargetProbe,
)
from huntline.domain.url_policy import check_target_url_safety, validate_http_url

__all__ = [
    "AlertDispatcher",
    "HuntlineRepository",
    "OpportunityDomain",
    "ProbeOutcome",
    "QualifiedOpportunity",
    "RawOpportunity",
    "SearchCriteria",
    "SourceConnector",
    "TargetProbe",
    "VerificationResult",
    "WatchDelivery",
    "WatchRecord",
    "canonical_opportunity_hash",
    "check_target_url_safety",
    "qualify_opportunities",
    "validate_http_url",
]
