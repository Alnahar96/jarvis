"""Integration manager (0.7.0): configuration, credentials, OAuth, health, calls and inbound webhooks.

Every call: the connector must be enabled and ready; parameters are validated against the action's model; the
HTTP client only reaches the connector's hosts; the egress gate refuses everything in Private mode (local services
such as n8n on 127.0.0.1 stay reachable); a shared slot limit (reduced under resource pressure) bounds parallel
external calls; the outcome is audited (connector, action, kind, status - never parameters or results).

The permission decision (scopes, approval with preview) happens before this in the policy engine; the manager is
the execution layer behind the tools `integration_read` / `integration_write` and the workflow engine.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from .base import Action, CallContext, Connector
from .credentials import CredentialStore
from .errors import IntegrationError
from .http import HttpClient, RateLimiter, Transport
from .oauth import OAuthManager

STORE_KEY = "integrations"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


HOOKS_KEY = "integrations.webhooks"
MAX_HOOK_BODY = 256 * 1024
HOOK_PER_MINUTE = 120
UNCERTAIN = ("service_error", "timeout", "unreachable", "invalid_response")


class Slots:
    """Bounded parallel external calls; capacity follows the resource manager (1 under pressure)."""

    def __init__(self, capacity: int = 4, wait_s: float = 30.0) -> None:
        self.capacity = capacity
        self.wait_s = wait_s
        self.active = 0
        self._cond = threading.Condition()

    def set_capacity(self, capacity: int) -> None:
        with self._cond:
            self.capacity = max(1, capacity)
            self._cond.notify_all()

    def __enter__(self) -> Slots:
        with self._cond:
            if not self._cond.wait_for(lambda: self.active < self.capacity, timeout=self.wait_s):
                raise IntegrationError("rate_limited_local", "too many integration calls at once")
            self.active += 1
        return self

    def __exit__(self, *exc: Any) -> None:
        with self._cond:
            self.active -= 1
            self._cond.notify_all()


class IntegrationManager:
    def __init__(self, settings: Any, store: Any, credentials: CredentialStore, *, guard: Any = None,
                 audit: Any = None, db: Any = None, transport: Transport | None = None,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep) -> None:
        self.settings = settings
        self.store = store
        self.credentials = credentials
        self.guard = guard
        self.audit = audit
        self.db = db
        self.transport = transport
        self.clock = clock
        self.sleep = sleep
        self.limiter = RateLimiter(sleep=sleep)
        self.slots = Slots()
        self.connectors: dict[str, Connector] = {}
        self.oauth = OAuthManager(credentials, self._token_client, clock=clock)
        self.cancel_check: Callable[[], None] | None = None
        self.last_health: dict[str, dict[str, Any]] = {}
        self.hook_listeners: list[Callable[[str, str, int], None]] = []
        self._hook_hits: dict[str, list[float]] = {}

    # ------------------------------------------------------------------ registry and configuration
    def register(self, connector: Connector) -> None:
        self.connectors[connector.id] = connector

    def get(self, cid: str) -> Connector:
        connector = self.connectors.get(cid)
        if connector is None:
            raise IntegrationError("not_configured", f"unknown integration {cid!r}")
        return connector

    def _all_config(self) -> dict[str, Any]:
        return dict(self.store.get(STORE_KEY, {}) or {}) if self.store is not None else {}

    def entry(self, cid: str) -> dict[str, Any]:
        return dict(self._all_config().get(cid) or {"enabled": False, "config": {}})

    def configure(self, cid: str, *, enabled: bool | None = None, config: dict[str, Any] | None = None) -> dict:
        connector = self.get(cid)
        entry = self.entry(cid)
        if config is not None:
            try:
                entry["config"] = connector.config_model.model_validate(config).model_dump(mode="json")
            except ValidationError as exc:
                fields = sorted({".".join(str(p) for p in e.get("loc", ())) for e in exc.errors()})
                raise IntegrationError("invalid_params", "invalid settings: " + ", ".join(fields)) from None
        if enabled is not None:
            entry["enabled"] = bool(enabled)
        everything = self._all_config()
        everything[cid] = entry
        self.store.set(STORE_KEY, everything)
        self._audit("integration_configured", "ok", cid)
        return self.status(cid)

    def set_secret(self, cid: str, kind: str, value: str) -> dict[str, Any]:
        connector = self.get(cid)
        allowed = set(connector.secret_kinds) | set(connector.optional_secrets) | (
            {"client_secret"} if connector.auth == "oauth2" else set())
        if kind not in allowed and not kind.startswith(("api:", "hook:")):
            raise IntegrationError("invalid_params", f"{cid} has no secret {kind!r}")
        if not isinstance(value, str) or not value.strip() or len(value) > 8192:
            raise IntegrationError("invalid_params", "empty or too long")
        self.credentials.set(cid, kind, value.strip())
        self._audit("integration_secret_saved", "ok", cid)
        return self.status(cid)

    def clear_secrets(self, cid: str) -> dict[str, Any]:
        self.get(cid)
        self.credentials.delete(cid)
        self._audit("integration_disconnected", "ok", cid)
        return self.status(cid)

    def _secret_fn(self, cid: str) -> Callable[[str], Any]:
        return lambda kind: self.credentials.get(cid, kind)

    def status(self, cid: str) -> dict[str, Any]:
        connector = self.get(cid)
        entry = self.entry(cid)
        config = entry.get("config") or {}
        oauth = self.credentials.get(cid, "oauth") if connector.auth == "oauth2" else None
        connected = bool(oauth) and not (oauth or {}).get("refresh_failed")
        missing = connector.missing(config, lambda k: self.credentials.has(cid, k), connected)
        if not entry.get("enabled"):
            state = "disabled"
        elif missing:
            state = "needs_setup"
        elif self.guard is not None and self.guard.private and not self._all_local(connector, config):
            state = "blocked_private"
        else:
            state = "ready"
        return {**connector.describe(), "enabled": bool(entry.get("enabled")), "status": state,
                "todo": missing, "config": config, "secrets_saved": self.credentials.kinds(cid),
                "connected": connected, "last_health": self.last_health.get(cid)}

    def statuses(self) -> list[dict[str, Any]]:
        return [self.status(cid) for cid in sorted(self.connectors)]

    def _all_local(self, connector: Connector, config: dict[str, Any]) -> bool:
        from ..privacy import is_local_host

        hosts = connector.allowed_hosts(config)
        allowed = self.guard.policy.allowed_hosts if self.guard is not None else ()
        return bool(hosts) and all(is_local_host(h, allowed) for h in hosts)

    # ------------------------------------------------------------------ HTTP and OAuth
    def client(self, connector: Connector, config: dict[str, Any],
               cancel_check: Callable[[], None] | None = None) -> HttpClient:
        per_minute = float(config.get("rate_per_minute") or connector.per_minute)
        return HttpClient(connector.id, allowed_hosts=connector.allowed_hosts(config), guard=self.guard,
                          transport=self.transport, limiter=self.limiter, per_minute=per_minute,
                          sleep=self.sleep, cancel_check=cancel_check or self.cancel_check,
                          allow_http_hosts=tuple(config.get("allow_http_hosts") or ()),
                          redirect_hosts=connector.redirect_hosts)

    def _token_client(self, cid: str, hosts: tuple[str, ...]) -> HttpClient:
        return HttpClient(f"{cid}:oauth", allowed_hosts=hosts, guard=self.guard, transport=self.transport,
                          limiter=self.limiter, per_minute=30, sleep=self.sleep, max_retries=1)

    def oauth_start(self, cid: str, redirect_uri: str) -> str:
        connector = self.get(cid)
        config = self.entry(cid).get("config") or {}
        oauth = connector.oauth_config(config, self._secret_fn(cid))
        if oauth is None:
            raise IntegrationError("not_configured", "enter the OAuth client ID first")
        if self.guard is not None:
            from ..privacy import EgressBlocked

            try:
                self.guard.check("integrations", oauth.token_url)
            except EgressBlocked:
                raise IntegrationError("blocked_by_private_mode") from None
        return self.oauth.start(cid, oauth, redirect_uri)

    def oauth_complete(self, state: str, code: str | None, error: str | None) -> str:
        cid = self.oauth.complete(state, code, error)
        self._audit("integration_connected", "ok", cid)
        return cid

    # ------------------------------------------------------------------ calls
    def context(self, cid: str, *, idempotency_key: str | None = None,
                cancel_check: Callable[[], None] | None = None) -> CallContext:
        connector = self.get(cid)
        entry = self.entry(cid)
        if not entry.get("enabled"):
            raise IntegrationError("disabled", f"switch on {connector.title} in Integrations")
        config = entry.get("config") or {}
        status = self.status(cid)
        if status["status"] == "needs_setup":
            raise IntegrationError("auth_required" if connector.auth == "oauth2" else "not_configured",
                                   status["todo"] or "")
        secret = self._secret_fn(cid)

        def token() -> str:
            oauth = connector.oauth_config(config, secret)
            if oauth is None:
                raise IntegrationError("not_configured", "OAuth client missing")
            return self.oauth.access_token(cid, oauth)

        return CallContext(connector, config, self.client(connector, config, cancel_check), token, secret,
                           idempotency_key=idempotency_key)

    def action(self, cid: str, name: str) -> Action:
        action = self.get(cid).actions().get(name)
        if action is None:
            raise IntegrationError("unknown_action", f"{cid}.{name}")
        return action

    def parse(self, cid: str, name: str, params: dict[str, Any]) -> tuple[Action, Any]:
        action = self.action(cid, name)
        try:
            return action, action.params.model_validate(params or {})
        except ValidationError as exc:
            fields = sorted({".".join(str(p) for p in e.get("loc", ())) or "params" for e in exc.errors()})
            raise IntegrationError("invalid_params", ", ".join(fields)) from None

    def preview(self, cid: str, name: str, params: dict[str, Any]) -> dict[str, Any]:
        action, parsed = self.parse(cid, name, params)
        body = action.preview(parsed) if action.preview else {"parameters": parsed.model_dump(mode="json")}
        return {"service": self.get(cid).title, "action": name, "kind": action.kind, **body}

    def call(self, cid: str, name: str, params: dict[str, Any], *, idempotency_key: str | None = None,
             cancel_check: Callable[[], None] | None = None) -> dict:
        action, parsed = self.parse(cid, name, params)
        ctx = self.context(cid, idempotency_key=idempotency_key or (None if action.kind == "read"
                                                                     else uuid.uuid4().hex),
                           cancel_check=cancel_check)
        started = time.monotonic()
        try:
            with self.slots:
                result = action.run(ctx, parsed)
        except IntegrationError as exc:
            self._audit("integration_call", "error", cid, error=exc.code, tool=f"{cid}.{name}")
            if action.kind != "read" and exc.code in UNCERTAIN:
                # the request may have reached the service: never claim it failed, never repeat it automatically
                exc.uncertain = True
                exc.detail = ((exc.detail + "; ") if exc.detail else "") + \
                    "it is unknown whether the service carried it out - check there before trying again"
            raise
        self._audit("integration_call", "ok", cid, tool=f"{cid}.{name}")
        return {"service": cid, "action": name, "kind": action.kind, "untrusted": action.untrusted,
                "ms": int((time.monotonic() - started) * 1000), "result": result}

    def health(self, cid: str) -> dict[str, Any]:
        connector = self.get(cid)
        try:
            ctx = self.context(cid)
            with self.slots:
                outcome = connector.health(ctx)
            result = {"ok": bool(outcome.get("ok")), **outcome}
        except IntegrationError as exc:
            result = {"ok": False, **exc.public()}
        result["checked_at"] = self.clock()
        self.last_health[cid] = result
        self._audit("integration_health", "ok" if result["ok"] else "error", cid, error=result.get("code"))
        return result

    # ------------------------------------------------------------------ inbound webhooks
    def _hooks(self) -> dict[str, Any]:
        return dict(self.store.get(HOOKS_KEY, {}) or {}) if self.store is not None else {}

    def create_hook(self, name: str) -> dict[str, Any]:
        name = (name or "").strip()[:60]
        if not name:
            raise IntegrationError("invalid_params", "name required")
        hook_id = uuid.uuid4().hex[:12]
        token = secrets.token_urlsafe(24)
        hooks = self._hooks()
        if len(hooks) >= 50:
            raise IntegrationError("invalid_params", "at most 50 webhooks")
        hooks[hook_id] = {"name": name, "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
                          "created": self.clock(), "enabled": True}
        self.store.set(HOOKS_KEY, hooks)
        self.credentials.set("webhooks", f"hook:{hook_id}", token)  # kept for HMAC verification
        self._audit("webhook_created", "ok", "webhooks")
        return {"id": hook_id, "name": name, "path": f"/hooks/{hook_id}/{token}", "token": token,
                "note": "shown once - only senders on this computer can reach it (JARVIS listens on 127.0.0.1)"}

    def list_hooks(self) -> list[dict[str, Any]]:
        out = []
        for hook_id, hook in sorted(self._hooks().items()):
            out.append({"id": hook_id, "name": hook["name"], "enabled": hook.get("enabled", True),
                        "created": hook.get("created"), "events": self._event_count(hook_id)})
        return out

    def delete_hook(self, hook_id: str) -> bool:
        hooks = self._hooks()
        if hooks.pop(hook_id, None) is None:
            return False
        self.store.set(HOOKS_KEY, hooks)
        self.credentials.delete("webhooks", f"hook:{hook_id}")
        return True

    def receive(self, hook_id: str, token: str, headers: dict[str, str], body: bytes) -> int:
        """Verify an inbound call; returns the stored event id. Raises IntegrationError('forbidden')."""
        hook = self._hooks().get(hook_id)
        if hook is None or not hook.get("enabled", True):
            raise IntegrationError("not_found")
        now = time.monotonic()
        window = [t for t in self._hook_hits.get(hook_id, []) if now - t < 60]
        if len(window) >= HOOK_PER_MINUTE:
            raise IntegrationError("rate_limited", "too many calls to this webhook")
        self._hook_hits[hook_id] = window + [now]
        if not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), hook["token_sha256"]):
            raise IntegrationError("forbidden", "bad token")
        signature = headers.get("x-hub-signature-256") or headers.get("x-jarvis-signature")
        if signature:  # optional HMAC (GitHub style); when present it must be right
            expected = "sha256=" + hmac.new(token.encode(), body, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature.strip(), expected):
                raise IntegrationError("forbidden", "bad signature")
        if len(body) > MAX_HOOK_BODY:
            raise IntegrationError("too_large")
        try:
            payload = json.loads(body.decode("utf-8")) if body else None
            text = json.dumps(payload, ensure_ascii=False)
        except (ValueError, UnicodeDecodeError):
            text = body.decode("utf-8", errors="replace")
        keep = {k: v for k, v in headers.items() if k in ("content-type", "user-agent", "x-github-event",
                                                           "x-n8n-workflow", "x-event-type")}
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO webhook_events (hook_id, hook_name, received_at, headers_json, body, status) "
                "VALUES (?, ?, ?, ?, ?, 'new')",
                (hook_id, hook["name"], _iso(self.clock()), json.dumps(keep), text[:MAX_HOOK_BODY]))
            event_id = int(cur.lastrowid)
        self._audit("webhook_received", "ok", "webhooks")
        for listener in list(self.hook_listeners):
            try:
                listener(hook_id, hook["name"], event_id)
            except Exception:  # noqa: BLE001 - a broken trigger never breaks reception
                pass
        return event_id

    def _event_count(self, hook_id: str) -> int:
        if self.db is None:
            return 0
        with self.db.read() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM webhook_events WHERE hook_id = ?", (hook_id,)).fetchone()[0])

    def event(self, event_id: int) -> dict[str, Any] | None:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM webhook_events WHERE id = ?", (event_id,)).fetchone()
        return dict(row) if row is not None else None

    def events(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT id, hook_id, hook_name, received_at, status, length(body) AS size "
                                "FROM webhook_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ audit
    def _audit(self, event: str, status: str, cid: str, *, error: str | None = None, tool: str | None = None) -> None:
        if self.audit is not None:
            self.audit.record(event_type=event, status=status, tool=tool or cid, external=True, error_code=error)
