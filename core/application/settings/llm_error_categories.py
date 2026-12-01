"""Safe categories for model-provider failures, free of any provider client code.

Kept apart from ``llm_capability_verifier`` so roles that only classify a provider
error (for example file transport diagnostics) do not carry the capability probes
and the model-provider execution family with them.
"""

from __future__ import annotations

import re


class CapabilityMismatchError(ValueError):
    """The provider answered, but failed one mandatory route contract probe."""

    def __init__(self, message: str, *, probe: str = "") -> None:
        super().__init__(message)
        self.probe = probe


_CANONICAL_CATEGORIES = (
    "authentication_error",
    "rate_limited",
    "timeout",
    "model_unavailable",
    "capability_mismatch",
    "file_input_unsupported",
    "file_input_too_large",
    "file_input_invalid",
    "invalid_response",
    "billing_quota_exceeded",
    "upstream_error",
)


def normalize_verification_error(error: Exception) -> str:
    """Map upstream failures to safe categories without leaking secrets."""
    message = str(error).lower()
    for category in _CANONICAL_CATEGORIES:
        if re.search(rf"(?<![a-z0-9_]){re.escape(category)}(?![a-z0-9_])", message):
            return category
    if isinstance(error, TimeoutError) or "timeout" in message or "timed out" in message:
        return "timeout"
    if any(
        token in message for token in ("401", "403", "api key", "unauthorized", "authentication")
    ):
        return "authentication_error"
    if any(token in message for token in ("429", "rate limit", "too many requests")):
        return "rate_limited"
    if any(
        token in message
        for token in (
            "credit balance",
            "billing quota",
            "insufficient balance",
            "insufficient credits",
        )
    ):
        return "billing_quota_exceeded"
    if any(token in message for token in ("not found", "model unavailable", "model_not_found")):
        return "model_unavailable"
    if isinstance(error, CapabilityMismatchError) or "capability mismatch" in message:
        return "capability_mismatch"
    if any(token in message for token in ("json", "schema", "malformed", "invalid response")):
        return "invalid_response"
    return "upstream_error"
