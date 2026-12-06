"""Domain models and value objects for huntline-oss."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class OpportunityDomain(StrEnum):
    """Supported discovery domains in Huntline."""

    B2B_LEADS = "b2b_leads"
    JOBS = "jobs"
    TENDERS = "tenders"
    A2A_AGENTS = "a2a_agents"
    CUSTOM = "custom"


class SearchCriteria(BaseModel):
    """Deterministic hard filters and scoring options for huntline_search."""

    domain: OpportunityDomain
    region: str | None = None
    language: str | None = None
    stack: list[str] = Field(default_factory=list)
    min_value: float | None = None
    max_value: float | None = None
    deadline_after: datetime | None = None
    limit: int = Field(default=10, ge=1, le=50)
    prefer_certified: bool = False


class RawOpportunity(BaseModel):
    """Normalized opportunity collected from a pluggable Huntline OSS connector."""

    id: str = Field(default_factory=lambda: f"opp_{uuid.uuid4().hex[:12]}")
    source_id: str = "local"
    domain: OpportunityDomain
    title: str
    entity: str = ""
    source_url: str
    region: str | None = None
    language: str | None = None
    stack: list[str] = Field(default_factory=list)
    value: float | None = None
    signals: list[str] = Field(default_factory=list)
    trust_attestation: str | None = None
    published_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime | None = Field(
        default_factory=lambda: datetime.now(UTC) + timedelta(days=7)
    )
    deadline_at: datetime | None = None
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class QualifiedOpportunity(BaseModel):
    """Filtered and fit-scored opportunity returned by Huntline."""

    id: str
    title: str
    source_url: str
    fit_score: int = Field(ge=0, le=100)
    matched_signals: list[str] = Field(default_factory=list)
    missing_criteria: list[str] = Field(default_factory=list)
    freshness_at: datetime
    certified: bool = False


class WatchRecord(BaseModel):
    """Registered radar watch for continuous notification."""

    id: str = Field(default_factory=lambda: f"wat_{uuid.uuid4().hex[:12]}")
    org_id: str = "local"
    agent_id: str = "default"
    criteria: SearchCriteria
    min_score: int = Field(default=70, ge=0, le=100)
    schedule: str = "hourly"
    callback_url: str
    max_monthly_cost: float | None = None
    status: str = "active"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class WatchDelivery(BaseModel):
    """Delivery audit record for a triggered watch notification."""

    id: str = Field(default_factory=lambda: f"dlv_{uuid.uuid4().hex[:12]}")
    watch_id: str
    opportunity_id: str
    fit_score: int
    delivered: bool
    task_id: str
    sent_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class VerificationResult(BaseModel):
    """Real-time liveness and validity check for an opportunity or Agent Card."""

    target: str
    active: bool
    status_code: int | None = None
    within_deadline: bool
    verified_at: datetime
    reason: str
