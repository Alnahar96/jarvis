"""Application errors with stable codes and safe, generic client messages (no stack traces)."""

from __future__ import annotations

from typing import Any

ERROR_MESSAGES: dict[str, str] = {
    "invalid_input": "The request is invalid.",
    "message_too_long": "The message is too long.",
    "payload_too_large": "The request body is too large.",
    "unauthenticated": "Not authenticated. Reload the page to start a new local session.",
    "csrf_failed": "CSRF check failed. Reload the page.",
    "origin_required": "An Origin header is required for this request.",
    "invalid_origin": "Request origin is not allowed.",
    "invalid_host": "Host header is not allowed.",
    "cross_site_request": "Cross-site requests are not allowed.",
    "non_loopback_client": "Only local (loopback) clients are allowed.",
    "not_found": "Not found.",
    "method_not_allowed": "Method not allowed.",
    "session_not_found": "Conversation session not found.",
    "rate_limited": "Too many requests. Please wait a moment.",
    "budget_exhausted": "The daily model budget is exhausted.",
    "provider_timeout": "The model provider did not respond in time.",
    "provider_error": "The model provider failed.",
    "deadline_exceeded": "The request took too long and was cancelled.",
    "idempotency_conflict": "This Idempotency-Key was already used for a different request.",
    "approval_not_found": "Confirmation not found.",
    "approval_foreign": "This confirmation belongs to a different session.",
    "approval_already_used": "This confirmation was already used.",
    "approval_expired": "This confirmation has expired. Ask again.",
    "approval_tampered": "This confirmation was altered and has been rejected.",
    "approval_invalid": "This confirmation is not valid.",
    "internal_error": "Internal error. See the server log.",
}


class AppError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def error_payload(code: str, request_id: str | None, **extra: Any) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": ERROR_MESSAGES.get(code, "Request failed.")}
    error.update(extra)
    return {"error": error, "request_id": request_id}
