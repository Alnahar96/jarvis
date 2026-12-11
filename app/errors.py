"""Application errors with stable codes and safe, generic client messages (no stack traces)."""

from __future__ import annotations

from typing import Any

ERROR_MESSAGES: dict[str, str] = {
    "hands_free_needs_local_engine": "Hands-free listening only uses speech recognition on this computer (local "
                                     "Whisper). Use push-to-talk for cloud recognition.",
    # 0.6 screen
    "protected_window": "This window belongs to an app that is never captured (password manager, sign-in, or on "
                        "your exclusion list).",
    "monitor_not_found": "There is no monitor with that number.",
    "window_required": "Name the window to capture.",
    "window_minimized": "That window is minimized; restore it first.",
    "invalid_target": "Unknown capture target.",
    "invalid_app_name": "That app name is not valid (use the program file name, e.g. notepad.exe).",
    "invalid_region": "That screen region is not valid.",
    "screen_monitoring_off": "Watching the screen is switched off in the current operating mode.",
    "watch_already_running": "A screen watch is already running. Stop it first.",
    "text_required": "Enter the text to wait for.",
    "ocr_unavailable": "Text recognition (OCR) is not installed, so the screen text cannot be read.",
    "no_display": "No screen is reachable from the JARVIS server process.",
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
    "provider_rate_limited": "The model provider's rate limit or free-tier quota was reached. Try again later.",
    "provider_auth_failed": "The model provider rejected the API key. Check your .env file.",
    "provider_model_not_found": "The configured model is not available for this API key.",
    "provider_unreachable": "The model provider could not be reached (network).",
    "provider_blocked": "The model provider blocked this request or response.",
    "blocked_by_private_mode": "Private mode is on: nothing may leave this computer. Use a local model (Ollama) "
                               "or switch the mode.",
    "microphone_muted": "The microphone is muted. Unmute it to use voice.",
    "unknown_mode": "This operating mode does not exist.",
    "wake_phrase_needs_local_engine": "Listening for an activation phrase only works with local speech recognition.",
    "wake_word_not_allowed": "The current operating mode does not allow wake-word listening.",
    "invalid_profile": "This mode profile is not valid.",
    "invalid_profile_name": "Profile names use lowercase letters, digits, - and _.",
    "privacy_cannot_be_relaxed": "A profile based on Private mode cannot let data leave this computer.",
    "private_mode_is_manual": "Only you can switch Private mode on or off.",
    "too_many_profiles": "Too many custom profiles (20 at most).",
    "busy": "Other tasks are running. Your operating mode allows only a limited number at once - please wait.",
    "provider_not_allowed": "This provider cannot be activated with the current configuration.",
    "paid_usage_disabled": "Paid model usage is disabled (JARVIS_ALLOW_PAID_USAGE=false).",
    "cost_limit_reached": "The daily cost limit for paid model usage was reached.",
    "deadline_exceeded": "The request took too long and was cancelled.",
    "idempotency_conflict": "This Idempotency-Key was already used for a different request.",
    "approval_not_found": "Confirmation not found.",
    "approval_foreign": "This confirmation belongs to a different session.",
    "approval_already_used": "This confirmation was already used.",
    "approval_expired": "This confirmation has expired. Ask again.",
    "approval_tampered": "This confirmation was altered and has been rejected.",
    "approval_invalid": "This confirmation is not valid.",
    "length_required": "A Content-Length header is required.",
    "unsupported_audio_format": "Audio must be WAV (the browser converts recordings automatically).",
    "invalid_audio": "The audio could not be read.",
    "audio_too_short": "The recording is too short.",
    "audio_too_long": "The recording is too long.",
    "voice_engine_unavailable": "This speech-to-text engine is not available.",
    "voice_engine_not_server_side": "This engine runs in the browser, not on the server.",
    "transcription_failed": "Speech recognition failed. Please type your message instead.",
    "consent_required": "This looks like sensitive personal information. Explicit consent is required.",
    "secret_not_stored": "Passwords, API keys and payment card numbers are never stored.",
    "internal_error": "Internal error. See the server log.",
}


class AppError(Exception):
    def __init__(self, status: int, code: str, detail: str | None = None) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.detail = detail  # safe, human-readable explanation (never secrets)


def error_payload(code: str, request_id: str | None, **extra: Any) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": ERROR_MESSAGES.get(code, "Request failed.")}
    error.update(extra)
    return {"error": error, "request_id": request_id}
