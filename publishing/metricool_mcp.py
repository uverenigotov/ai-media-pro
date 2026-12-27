"""Minimal, dependency-free client for Metricool's remote Streamable HTTP MCP.

Authentication is supplied by the hosting MCP client through a short-lived OAuth
access token. This module deliberately does not implement an OAuth login flow or
store credentials; use a supported OAuth-capable MCP host for authorization.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping

DEFAULT_ENDPOINT = "https://ai.metricool.com/mcp"
DEFAULT_TIMEOUT_SECONDS = 25
SUPPORTED_NETWORKS = frozenset({
    "twitter", "facebook", "instagram", "linkedin", "pinterest",
    "youtube", "tiktok", "bluesky", "threads", "gmb",
})


def _secret_value(name: str) -> str:
    """Read a runtime secret without exposing it to UI or logs."""
    value = os.getenv(name, "").strip()
    if value:
        return value
    try:
        import streamlit as st
        return str(st.secrets.get(name, "")).strip()
    except Exception:
        return ""


class MetricoolMCPError(RuntimeError):
    """Safe Metricool MCP error without credential-bearing response bodies."""


@dataclass(frozen=True)
class MCPTool:
    name: str
    description: str
    input_schema: dict[str, Any]


class MetricoolMCPClient:
    """Small synchronous Streamable HTTP MCP client using a supplied OAuth token."""

    def __init__(
        self,
        access_token: str | None = None,
        *,
        endpoint: str = DEFAULT_ENDPOINT,
        timeout: int = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self.endpoint = endpoint.strip()
        self.access_token = (access_token or _secret_value("METRICOOL_MCP_ACCESS_TOKEN")).strip()
        self.timeout = max(3, min(int(timeout), 90))
        self._session_id: str | None = None
        self._request_id = 0
        self._initialized = False
        self._tools_cache: list[MCPTool] | None = None
        self._tools_cached_at = 0.0
        if not self.endpoint.startswith("https://"):
            raise ValueError("Metricool MCP endpoint must use HTTPS.")

    @property
    def configured(self) -> bool:
        return bool(self.access_token)

    def _headers(self) -> dict[str, str]:
        if not self.access_token:
            raise MetricoolMCPError(
                "Metricool MCP is not authorized. Connect through an OAuth-capable MCP host "
                "and provide its short-lived access token through the runtime secret store."
            )
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    @staticmethod
    def _decode_response(raw: bytes, content_type: str) -> dict[str, Any] | None:
        if not raw:
            return None
        text = raw.decode("utf-8", errors="replace")
        if "text/event-stream" in content_type:
            payloads = [
                line[5:].strip()
                for line in text.splitlines()
                if line.startswith("data:") and line[5:].strip() not in ("[DONE]", "")
            ]
            if not payloads:
                return None
            text = payloads[-1]
        try:
            decoded = json.loads(text)
        except json.JSONDecodeError as exc:
            raise MetricoolMCPError("Metricool MCP returned an unreadable response.") from exc
        return decoded if isinstance(decoded, dict) else None

    def _post(self, payload: Mapping[str, Any]) -> dict[str, Any] | None:
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                self._session_id = response.headers.get("Mcp-Session-Id", self._session_id)
                content_type = response.headers.get("Content-Type", "")
                return self._decode_response(response.read(), content_type)
        except urllib.error.HTTPError as exc:
            # Do not expose server body: it may contain account or authorization details.
            if exc.code in (401, 403):
                raise MetricoolMCPError("Metricool authorization failed or has expired. Reconnect via OAuth.") from None
            if exc.code == 429:
                raise MetricoolMCPError("Metricool rate limit reached. Try again later.") from None
            raise MetricoolMCPError(f"Metricool MCP request failed (HTTP {exc.code}).") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise MetricoolMCPError("Could not reach Metricool MCP. Check the connection and try again.") from None

    def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
        self._request_id += 1
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": method,
        }
        if params is not None:
            payload["params"] = params
        response = self._post(payload)
        if response and response.get("error"):
            error = response["error"]
            code = error.get("code") if isinstance(error, dict) else "unknown"
            raise MetricoolMCPError(f"Metricool MCP tool request returned error {code}.")
        return response

    def initialize(self) -> None:
        if self._initialized:
            return
        response = self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "ai-media-pro", "version": "0.1.0"},
            },
        )
        if not response or not isinstance(response.get("result"), dict):
            raise MetricoolMCPError("Metricool MCP did not complete initialization.")
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._initialized = True

    def list_tools(
        self, *, force_refresh: bool = False, max_age_seconds: int = 300
    ) -> list[MCPTool]:
        """Return discovered tools, reusing the session cache for up to five minutes.

        Call with force_refresh=True after an explicit reconnect or when the
        Metricool server reports that a previously discovered tool is unavailable.
        """
        now = time.monotonic()
        max_age = max(0, int(max_age_seconds))
        if (
            not force_refresh
            and self._tools_cache is not None
            and now - self._tools_cached_at < max_age
        ):
            return list(self._tools_cache)

        self.initialize()
        response = self._rpc("tools/list", {})
        result = response.get("result", {}) if response else {}
        raw_tools = result.get("tools", []) if isinstance(result, dict) else []
        tools: list[MCPTool] = []
        for item in raw_tools:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            tools.append(
                MCPTool(
                    name=str(item["name"]),
                    description=str(item.get("description") or ""),
                    input_schema=item.get("inputSchema") if isinstance(item.get("inputSchema"), dict) else {},
                )
            )
        self._tools_cache = tools
        self._tools_cached_at = now
        return list(tools)


    @staticmethod
    def _tool_error_detail(result: Mapping[str, Any], access_token: str = "") -> str:
        """Extract a useful provider error while keeping credentials out of UI."""
        candidates: list[str] = []

        def collect(value: Any) -> None:
            if isinstance(value, str):
                text = value.strip()
                if not text:
                    return
                try:
                    decoded = json.loads(text)
                except (json.JSONDecodeError, TypeError):
                    candidates.append(text)
                else:
                    collect(decoded)
            elif isinstance(value, Mapping):
                for key in ("message", "error", "detail", "description", "reason"):
                    if key in value:
                        collect(value[key])
            elif isinstance(value, list):
                for item in value:
                    collect(item)

        collect(result.get("structuredContent"))
        collect(result.get("content"))
        if not candidates:
            return ""

        detail = next((item for item in candidates if item), "")
        # MCP servers sometimes echo authorization headers or credentials in errors.
        if access_token:
            detail = detail.replace(access_token, "[REDACTED]")
        import re
        detail = re.sub(r"(?i)(bearer\\s+)[^\\s,;]+", r"\\1[REDACTED]", detail)
        detail = re.sub(
            r"(?i)(access[_ -]?token|refresh[_ -]?token|client[_ -]?secret)(\\s*[:=]\\s*)[^\\s,;]+",
            r"\\1\\2[REDACTED]",
            detail,
        )
        detail = " ".join(detail.split())
        return detail[:600]

    def call_tool(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        if not name or not isinstance(arguments, Mapping):
            raise ValueError("A tool name and an argument object are required.")
        available = {tool.name for tool in self.list_tools()}
        if name not in available:
            raise MetricoolMCPError(
                f"Metricool MCP tool '{name}' is not available in this account or server version."
            )
        response = self._rpc("tools/call", {"name": name, "arguments": dict(arguments)})
        result = response.get("result", {}) if response else {}
        if not isinstance(result, dict):
            raise MetricoolMCPError("Metricool MCP returned an unexpected tool result.")
        if result.get("isError"):
            detail = self._tool_error_detail(result, self.access_token)
            message = f"Metricool MCP tool '{name}' reported an error."
            if detail:
                message = f"{message} {detail}"
            raise MetricoolMCPError(message)
        return result

    def get_brands(self) -> dict[str, Any]:
        """Read Metricool brands through the discovered brand-settings tool."""
        tools = {tool.name for tool in self.list_tools()}
        candidates = ("getBrandSettings", "get_brand_settings", "get_brands")
        tool_name = next((name for name in candidates if name in tools), None)
        if not tool_name:
            raise MetricoolMCPError("This Metricool MCP server does not expose a brand-listing tool.")
        return self.call_tool(tool_name, {})

    @staticmethod
    def parse_brands(result: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Normalize Metricool MCP text content into brand records."""
        content = result.get("content", [])
        for item in content if isinstance(content, list) else []:
            if not isinstance(item, dict) or not isinstance(item.get("text"), str):
                continue
            try:
                payload = json.loads(item["text"])
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                records = payload.get("data", payload.get("brands", []))
                if isinstance(records, list):
                    return [record for record in records if isinstance(record, dict)]
            if isinstance(payload, list):
                return [record for record in payload if isinstance(record, dict)]
        direct = result.get("data", result.get("brands", []))
        if isinstance(direct, list):
            return [record for record in direct if isinstance(record, dict)]
        return []

    @staticmethod
    def connected_networks(brand: Mapping[str, Any]) -> set[str]:
        """Map connected brand fields to Metricool provider names."""
        networks = brand.get("networksData")
        if not isinstance(networks, Mapping):
            return set()
        field_map = {
            "twitterData": "twitter",
            "facebookData": "facebook",
            "instagramData": "instagram",
            "linkedinData": "linkedin",
            "pinterestData": "pinterest",
            "youtubeData": "youtube",
            "tiktokData": "tiktok",
            "blueskyData": "bluesky",
            "threadsData": "threads",
            "gbpData": "gmb",
        }
        return {provider for field, provider in field_map.items() if networks.get(field)}

    @classmethod
    def is_provider_connected(cls, brand: Mapping[str, Any], provider: str) -> bool:
        """Return whether a provider is present in the selected brand."""
        return provider in cls.connected_networks(brand)

    def schedule_post(self, tool_name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """Schedule only through an explicitly named, discovered write tool.

        The caller must enforce AI MEDIA PRO's per-post user approval gate before
        calling this method. No automatic retries are performed because a second
        call could create a duplicate post.
        """
        tool = next((item for item in self.list_tools() if item.name == tool_name), None)
        if tool is None:
            raise MetricoolMCPError("The selected Metricool scheduling tool is not available.")
        if "schedule" not in tool.name.casefold() and "create" not in tool.name.casefold():
            raise ValueError("Only a discovered scheduling/creation tool can be used here.")
        return self.call_tool(tool.name, arguments)
