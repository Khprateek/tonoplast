"""
Open Core extension points for Tonoplast Enterprise and Tonoplast Cloud plugins.

Community edition uses the default local implementations; commercial editions register
ERP connectors, EDI parsers, OIDC/SAML SSO providers, RBAC policies, and escalation sinks
without forking the core package.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable
import urllib.request

import pandas as pd


@dataclass(frozen=True)
class TenantContext:
    """Workspace and plant execution context (single-tenant default in Community)."""

    tenant_id: str = "default"
    plant_id: str = "PLANT-1"
    user_id: str = "materials_planner"
    roles: tuple[str, ...] = ("planner",)


@runtime_checkable
class ConnectorPlugin(Protocol):
    """Interface for inbound ERP / EDI connectors (SAP, Oracle, EDI 856/850)."""

    name: str

    def fetch_table(self, table_name: str, tenant: TenantContext) -> pd.DataFrame:
        ...


@runtime_checkable
class AuthProvider(Protocol):
    """Interface for authentication and RBAC enforcement (SSO/SAML/OIDC in Enterprise)."""

    def current_tenant(self) -> TenantContext:
        ...

    def can_approve_override(self, tenant: TenantContext) -> bool:
        ...


@runtime_checkable
class NotificationSink(Protocol):
    """Interface for alerting & escalation sinks (Slack, Teams, Email, PagerDuty)."""

    def notify_shortage(self, payload: Dict[str, Any], tenant: TenantContext) -> None:
        ...


class WebhookNotificationSink:
    """POSTs events to a webhook: raw JSON payload, or ``{"text": ...}`` for Slack / Teams incoming webhooks."""

    def __init__(self, url: str, text_format: bool = False, timeout: float = 5.0) -> None:
        if not url.lower().startswith(("https://", "http://")):
            raise ValueError("Webhook URL must start with http:// or https://")
        self.url = url
        self.text_format = text_format
        self.timeout = timeout

    def notify_shortage(self, payload: Dict[str, Any], tenant: TenantContext) -> None:
        if self.text_format:
            details = ", ".join(f"{k}={v}" for k, v in payload.items() if k != "event")
            body: Dict[str, Any] = {"text": f"[Tonoplast {tenant.plant_id}] {payload.get('event', 'EVENT')}: {details}"}
        else:
            body = {**payload, "tenant_id": tenant.tenant_id, "plant_id": tenant.plant_id}
        req = urllib.request.Request(
            self.url,
            data=json.dumps(body, default=str).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        # ponytail: synchronous POST with a short timeout; move to a background queue if webhooks get slow.
        with urllib.request.urlopen(req, timeout=self.timeout):
            pass


class DefaultLocalAuthProvider:
    """Permissive single-workspace auth provider used by Tonoplast Community."""

    def __init__(self, default_user: str = "materials_planner") -> None:
        self._default_user = default_user

    def current_tenant(self) -> TenantContext:
        return TenantContext(user_id=self._default_user)

    def can_approve_override(self, tenant: TenantContext) -> bool:
        return True


@dataclass
class PluginRegistry:
    """Holds active extension plugins discovered via entry points or explicit registration."""

    connectors: Dict[str, ConnectorPlugin] = field(default_factory=dict)
    auth_provider: AuthProvider = field(default_factory=DefaultLocalAuthProvider)
    notification_sinks: List[NotificationSink] = field(default_factory=list)
    discovered_plugins: List[str] = field(default_factory=list)

    def register_connector(self, connector: ConnectorPlugin) -> None:
        self.connectors[connector.name] = connector

    def register_notification_sink(self, sink: NotificationSink) -> None:
        self.notification_sinks.append(sink)

    def register_env_notification_sinks(self) -> int:
        """Register built-in sinks from ``TONOPLAST_WEBHOOK_URL`` (JSON) / ``TONOPLAST_SLACK_WEBHOOK_URL`` (text)."""
        added = 0
        for env_key, text_format in (("TONOPLAST_WEBHOOK_URL", False), ("TONOPLAST_SLACK_WEBHOOK_URL", True)):
            url = os.getenv(env_key, "").strip()
            if url:
                self.register_notification_sink(WebhookNotificationSink(url, text_format=text_format))
                added += 1
        return added

    def set_auth_provider(self, provider: AuthProvider) -> None:
        self.auth_provider = provider

    def discover_entrypoint_plugins(self, group: str = "tonoplast.plugins") -> List[str]:
        """Discovers installed third-party or Enterprise plugin packages via importlib.metadata."""
        loaded: List[str] = []
        try:
            from importlib.metadata import entry_points

            eps = entry_points(group=group)
            for ep in eps:
                plugin_init = ep.load()
                plugin_init(self)
                loaded.append(ep.name)
                if ep.name not in self.discovered_plugins:
                    self.discovered_plugins.append(ep.name)
        except Exception:
            pass
        return loaded
