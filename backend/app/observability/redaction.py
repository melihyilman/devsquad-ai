"""Deterministic secret redaction across logs, SSE events, tool results, and artifacts."""

from __future__ import annotations

import re
from typing import Any

# Common secret and credential token patterns
_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"gh[pousr]_[A-Za-z0-9_]{20,}"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), "[REDACTED_GITHUB_PAT]"),
    (re.compile(r"sk-(?:proj-|ant-)?[A-Za-z0-9_\-]{20,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{30,}"), "[REDACTED_GOOGLE_KEY]"),
    (
        re.compile(r"(?i)(authorization\s*:\s*(?:bearer|token)\s+)[^\s\"']+"),
        r"\1[REDACTED_TOKEN]",
    ),
    (
        re.compile(r"(?i)(https?://[^/\s:@]+:)([^@\s/]+)(@github\.com)"),
        r"\1[REDACTED_CREDENTIAL]\3",
    ),
    (
        re.compile(
            r"(?i)((?:api[_-]?key|secret|password|passwd|access[_-]?token|private[_-]?key)"
            r"\s*[=:]\s*[\"']?)([^\s\"',;}{]{8,})"
        ),
        r"\1[REDACTED_SECRET]",
    ),
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
        "[REDACTED_PRIVATE_KEY]",
    ),
]

_SENSITIVE_DICT_KEYS = {
    "password",
    "passwd",
    "secret",
    "api_key",
    "apikey",
    "llm_api_key",
    "embedding_api_key",
    "qdrant_api_key",
    "github_token",
    "access_token",
    "refresh_token",
    "authorization",
    "private_key",
    "client_secret",
}


class SecretRedactor:
    """Scrubs configured secrets and known credential patterns from strings and nested payloads."""

    def __init__(self, explicit_secrets: list[str] | None = None) -> None:
        self._explicit = [s for s in (explicit_secrets or []) if s and len(s) >= 8]

    def redact_text(self, text: str) -> str:
        if not text:
            return text
        cleaned = text
        for raw_secret in self._explicit:
            if raw_secret in cleaned:
                cleaned = cleaned.replace(raw_secret, "[REDACTED_CONFIG_SECRET]")
        for pattern, replacement in _SECRET_PATTERNS:
            cleaned = pattern.sub(replacement, cleaned)
        return cleaned

    def redact_obj(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            sanitized: dict[Any, Any] = {}
            for k, v in value.items():
                key_lower = str(k).lower()
                if key_lower in _SENSITIVE_DICT_KEYS and v not in (None, "", []):
                    sanitized[k] = "[REDACTED]"
                else:
                    sanitized[k] = self.redact_obj(v)
            return sanitized
        if isinstance(value, list):
            return [self.redact_obj(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_obj(item) for item in value)
        return value
