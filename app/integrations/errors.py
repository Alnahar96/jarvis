"""Structured integration errors: a stable code the engine, the UI and the model can act on."""

from __future__ import annotations

from typing import Any

CODES = {
    "not_configured": "the integration is not set up yet",
    "disabled": "the integration is switched off",
    "auth_required": "connect the account first (Integrations)",
    "auth_expired": "the authorization expired or was revoked - connect again",
    "forbidden": "the service refused access (missing permission/scope)",
    "not_found": "the item does not exist (or is not visible to this account)",
    "bad_request": "the service rejected the request",
    "conflict": "the item changed in the meantime",
    "rate_limited": "the service asks to slow down",
    "rate_limited_local": "JARVIS's own rate limit for this integration was reached",
    "service_error": "the service had an internal error",
    "unreachable": "the service could not be reached",
    "timeout": "the service did not answer in time",
    "invalid_response": "the service answered with something unexpected",
    "too_large": "the response or upload is too large",
    "host_not_allowed": "this integration may not contact that address",
    "unknown_action": "this integration has no such action",
    "invalid_params": "the parameters do not match the action",
    "blocked_by_private_mode": "Private mode: nothing may leave this computer",
    "credential_store_unavailable": "no secure place to keep the credential on this computer",
    "cancelled": "stopped",
}


class IntegrationError(Exception):
    def __init__(self, code: str, detail: str = "", *, status: int | None = None,
                 retry_after: float | None = None) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code if code in CODES else "service_error"
        self.detail = detail[:500]
        self.status = status
        self.retry_after = retry_after
        self.uncertain = False  # a write/send that may have happened (set by the manager)

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": CODES.get(self.code, self.code)}
        if self.detail:
            out["detail"] = self.detail
        if self.status:
            out["http_status"] = self.status
        if self.uncertain:
            out["outcome"] = "unknown"
        return out
