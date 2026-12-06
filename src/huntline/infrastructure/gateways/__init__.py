"""Outbound network gateway adapters for huntline-oss."""

from huntline.infrastructure.gateways.http_probe import HttpxTargetProbe
from huntline.infrastructure.gateways.webhook_alert_dispatcher import A2AWebhookAlertDispatcher

__all__ = ["A2AWebhookAlertDispatcher", "HttpxTargetProbe"]
