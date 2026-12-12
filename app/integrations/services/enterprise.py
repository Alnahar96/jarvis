"""Extensible enterprise interfaces (0.7.0): SAP OData services and Microsoft Power Platform.

SAP: a generic OData client (v2 and v4) for one service root, e.g.
  https://host/sap/opu/odata/sap/API_BUSINESS_PARTNER/   (v2)   or   https://host/odata/v4/...   (v4)
Authentication: basic (user + password as secret) or bearer token. Writes fetch an X-CSRF-Token first (SAP Gateway)
and reuse its session cookie. Specific SAP services (SAP BTP, S/4HANA APIs, Integration Suite) can subclass
`SapODataConnector` and add typed actions; see docs/APPLICATION_INTEGRATIONS.md.

Power Platform:
- Power Automate: flows that start with "When an HTTP request is received". The flow URL contains a signature, so the
  whole URL is stored as a secret (`flow:<name>`); the configuration only lists the names.
- Dataverse Web API: OAuth (Microsoft identity, scope <environment>/user_impersonation), query and create rows.

Verification: tested against local imitations only. No SAP system or Power Platform tenant was available.
"""

from __future__ import annotations

import base64
import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..base import Action, CallContext, Connector, Params, preview_fields
from ..errors import IntegrationError
from ..oauth import OAuthConfig

ENTITY = r"^[A-Za-z_][A-Za-z0-9_.]{0,127}$"


def _https_url(value: str) -> str:
    parts = urllib.parse.urlsplit(value)
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.query:
        raise ValueError("http(s)://host/path without credentials or query")
    return value.rstrip("/") + "/"


class SapConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service_root: str = Field(default="", max_length=400)
    odata_version: Literal["v2", "v4"] = "v2"
    auth: Literal["basic", "bearer"] = "basic"
    username: str = Field(default="", max_length=120)
    sap_client: str = Field(default="", pattern=r"^(\d{3})?$")
    rate_per_minute: float = Field(default=60, ge=1, le=600)

    @field_validator("service_root")
    @classmethod
    def _root(cls, value: str) -> str:
        return _https_url(value) if value else value


class SapQuery(Params):
    entity_set: str = Field(pattern=ENTITY)
    filter: str = Field(default="", max_length=1000, description="OData $filter, e.g. City eq 'Augsburg'")
    select: list[str] = Field(default_factory=list, max_length=50)
    orderby: str = Field(default="", max_length=200)
    top: int = Field(default=20, ge=1, le=200)


class SapGet(Params):
    entity_set: str = Field(pattern=ENTITY)
    key: str = Field(min_length=1, max_length=300, description="key predicate, e.g. '1000123' or BusinessPartner='17'")


class SapCreate(Params):
    entity_set: str = Field(pattern=ENTITY)
    data: dict[str, Any]


class SapUpdate(SapGet):
    data: dict[str, Any]


class NoParams(Params):
    pass


def _key(key: str) -> str:
    if re.fullmatch(r"\d+", key):
        return key
    if "=" in key or key.startswith("'"):
        if re.search(r"[()]|//|\.\.", key):
            raise IntegrationError("invalid_params", "key")
        return key
    return "'" + key.replace("'", "''") + "'"


class SapODataConnector(Connector):
    id = "sap_odata"
    title = "SAP (OData service)"
    group = "enterprise"
    auth = "basic"
    config_model = SapConfig
    optional_secrets = ("password", "token")
    setup = "Service root URL of one OData service, version, user (basic) - then save the password or token."

    def allowed_hosts(self, config: dict[str, Any]) -> tuple[str, ...]:
        root = SapConfig.model_validate(config or {}).service_root
        return (urllib.parse.urlsplit(root).hostname or "",) if root else ()

    def missing(self, config: dict[str, Any], has_secret: Any, connected: bool) -> str | None:
        cfg = SapConfig.model_validate(config or {})
        if not cfg.service_root:
            return "enter the service root URL"
        if cfg.auth == "basic" and not cfg.username:
            return "enter the user name"
        kind = "password" if cfg.auth == "basic" else "token"
        return None if has_secret(kind) else f"save the {kind}"

    def auth_headers(self, ctx: CallContext) -> dict[str, str]:
        cfg = SapConfig.model_validate(ctx.config or {})
        if cfg.auth == "basic":
            pw = ctx.secret("password")
            if not pw:
                raise IntegrationError("auth_required", "no password saved")
            return {"Authorization": "Basic " + base64.b64encode(f"{cfg.username}:{pw}".encode()).decode()}
        token = ctx.secret("token")
        if not token:
            raise IntegrationError("auth_required", "no token saved")
        return {"Authorization": f"Bearer {token}"}

    def _url(self, ctx: CallContext, tail: str) -> str:
        cfg = SapConfig.model_validate(ctx.config or {})
        return cfg.service_root + tail

    def _params(self, ctx: CallContext, extra: dict[str, Any]) -> dict[str, Any]:
        cfg = SapConfig.model_validate(ctx.config or {})
        params = {k: v for k, v in extra.items() if v not in (None, "", [])}
        if cfg.odata_version == "v2":
            params["$format"] = "json"
        if cfg.sap_client:
            params["sap-client"] = cfg.sap_client
        return params

    @staticmethod
    def _rows(data: Any) -> list[Any]:
        if isinstance(data, dict):
            if "value" in data:
                return data["value"]
            d = data.get("d")
            if isinstance(d, dict):
                return d.get("results", [d])
        return []

    def _csrf(self, ctx: CallContext) -> dict[str, str]:
        resp = ctx.raw("GET", self._url(ctx, ""), params=self._params(ctx, {}), headers={"X-CSRF-Token": "Fetch"})
        token = resp.headers.get("x-csrf-token")
        if not token:
            return {}
        cookies = "; ".join(c.split(";", 1)[0] for c in re.split(r",(?=[^ ;]+=)", resp.headers.get("set-cookie", ""))
                            if c.strip())
        return {"X-CSRF-Token": token, **({"Cookie": cookies} if cookies else {})}

    def actions(self) -> dict[str, Action]:
        def metadata(ctx: CallContext, p: NoParams) -> dict[str, Any]:
            resp = ctx.raw("GET", self._url(ctx, "$metadata"), params=self._params(ctx, {}) | {"$format": None},
                           headers={"Accept": "application/xml"})
            try:
                root = ET.fromstring(resp.body)
            except ET.ParseError as exc:
                raise IntegrationError("invalid_response", "metadata is not XML") from exc
            sets = [e.get("Name") for e in root.iter() if e.tag.endswith("EntitySet")]
            types = {}
            for et in (e for e in root.iter() if e.tag.endswith("EntityType")):
                types[et.get("Name")] = [p.get("Name") for p in et if p.tag.endswith("Property")][:40]
            return {"entity_sets": sets[:200], "entity_types": dict(list(types.items())[:60])}

        def query(ctx: CallContext, p: SapQuery) -> dict[str, Any]:
            data = ctx.call("GET", self._url(ctx, p.entity_set), params=self._params(ctx, {
                "$filter": p.filter, "$select": ",".join(p.select), "$orderby": p.orderby, "$top": p.top}))
            return {"rows": self._rows(data)[:p.top]}

        def get(ctx: CallContext, p: SapGet) -> dict[str, Any]:
            data = ctx.call("GET", self._url(ctx, f"{p.entity_set}({_key(p.key)})"), params=self._params(ctx, {}))
            rows = self._rows(data)
            return {"row": rows[0] if rows else data}

        def create(ctx: CallContext, p: SapCreate) -> dict[str, Any]:
            data = ctx.call("POST", self._url(ctx, p.entity_set), params=self._params(ctx, {}), json_body=p.data,
                            headers=self._csrf(ctx))
            rows = self._rows(data)
            return {"created": rows[0] if rows else data}

        def update(ctx: CallContext, p: SapUpdate) -> dict[str, Any]:
            cfg = SapConfig.model_validate(ctx.config or {})
            method = "PATCH" if cfg.odata_version == "v4" else "MERGE"
            headers = self._csrf(ctx)
            if method == "MERGE":  # many HTTP stacks do not support MERGE: X-HTTP-Method tunnelling (SAP Gateway)
                method, headers = "POST", {**headers, "X-HTTP-Method": "MERGE"}
            ctx.raw(method, self._url(ctx, f"{p.entity_set}({_key(p.key)})"), params=self._params(ctx, {}),
                    json_body=p.data, headers=headers)
            return {"updated": f"{p.entity_set}({p.key})"}

        return {
            "metadata": Action("metadata", "Entity sets and fields of the service", "read", NoParams, metadata,
                               untrusted=False),
            "query": Action("query", "Read rows ($filter/$select/$orderby/$top)", "read", SapQuery, query),
            "get_entity": Action("get_entity", "Read one row by key", "read", SapGet, get),
            "create_entity": Action("create_entity", "Create a row (asks first)", "write", SapCreate, create,
                                    lambda p: preview_fields(entity_set=p.entity_set, data=p.data)),
            "update_entity": Action("update_entity", "Change fields of a row (asks first)", "write", SapUpdate, update,
                                    lambda p: preview_fields(entity=f"{p.entity_set}({p.key})", changes=p.data)),
        }

    def health(self, ctx: CallContext) -> dict[str, Any]:
        ctx.raw("GET", self._url(ctx, "$metadata"), params=self._params(ctx, {}) | {"$format": None},
                headers={"Accept": "application/xml"})
        return {"ok": True, "detail": "service metadata readable"}


class FlowsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    flows: list[str] = Field(default_factory=list, max_length=30, description="names; each URL is saved as a secret")
    rate_per_minute: float = Field(default=30, ge=1, le=300)

    @field_validator("flows")
    @classmethod
    def _names(cls, values: list[str]) -> list[str]:
        for value in values:
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", value):
                raise ValueError("lowercase names")
        return values


class FlowTrigger(Params):
    flow: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")
    payload: dict[str, Any] = Field(default_factory=dict)


class PowerAutomateConnector(Connector):
    id = "power_automate"
    title = "Power Automate (HTTP-triggered flows)"
    group = "enterprise"
    auth = "per_flow"
    hosts = ("*.logic.azure.com", "*.powerplatform.com", "*.api.powerplatform.com")
    config_model = FlowsConfig
    setup = ("In the flow: trigger 'When an HTTP request is received' -> copy its URL. Here: add a name, then save "
             "the URL as that flow's secret (it contains a signature).")

    def missing(self, config: dict[str, Any], has_secret: Any, connected: bool) -> str | None:
        flows = FlowsConfig.model_validate(config or {}).flows
        if not flows:
            return "add a flow"
        for name in flows:
            if not has_secret(f"api:{name}"):
                return f"save the URL of {name}"
        return None

    def actions(self) -> dict[str, Action]:
        def trigger(ctx: CallContext, p: FlowTrigger) -> dict[str, Any]:
            if p.flow not in FlowsConfig.model_validate(ctx.config or {}).flows:
                raise IntegrationError("not_configured", f"no flow named {p.flow!r}")
            url = str(ctx.secret(f"api:{p.flow}") or "")
            if not url:
                raise IntegrationError("auth_required", "flow URL not saved")
            resp = ctx.client.request("POST", url, json_body=p.payload, idempotency_key=ctx.idempotency_key,
                                      secrets=[url])
            return {"status": resp.status, "answer": resp.text()[:4000]}

        return {"trigger_flow": Action("trigger_flow", "Start a configured flow with a JSON payload (asks first)",
                                       "send", FlowTrigger, trigger,
                                       lambda p: preview_fields(flow=p.flow, payload=p.payload))}


class DataverseConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    environment_url: str = Field(default="", max_length=300, description="e.g. https://contoso.crm4.dynamics.com")
    client_id: str = Field(default="", max_length=100)
    tenant: str = Field(default="organizations", max_length=100)
    rate_per_minute: float = Field(default=60, ge=1, le=600)

    @field_validator("environment_url")
    @classmethod
    def _env(cls, value: str) -> str:
        if not value:
            return value
        parts = urllib.parse.urlsplit(value)
        if parts.scheme != "https" or not (parts.hostname or "").endswith(".dynamics.com"):
            raise ValueError("https://<org>.crm*.dynamics.com")
        return f"https://{parts.hostname}"


class RowsQuery(Params):
    table: str = Field(pattern=r"^[a-z_][a-z0-9_]{0,63}$", description="entity set name, e.g. accounts")
    select: list[str] = Field(default_factory=list, max_length=40)
    filter: str = Field(default="", max_length=1000)
    top: int = Field(default=20, ge=1, le=200)


class RowCreate(Params):
    table: str = Field(pattern=r"^[a-z_][a-z0-9_]{0,63}$")
    data: dict[str, Any]


class DataverseConnector(Connector):
    id = "dataverse"
    title = "Dataverse (Power Platform)"
    group = "enterprise"
    auth = "oauth2"
    redirect_host = "localhost"
    config_model = DataverseConfig
    setup = "Environment URL + an Entra ID app (public client, Dynamics CRM user_impersonation permission)."

    def allowed_hosts(self, config: dict[str, Any]) -> tuple[str, ...]:
        url = DataverseConfig.model_validate(config or {}).environment_url
        return ((urllib.parse.urlsplit(url).hostname or "",) if url else ()) + ("login.microsoftonline.com",)

    def oauth_config(self, config: dict[str, Any], secret: Any) -> OAuthConfig | None:
        cfg = DataverseConfig.model_validate(config or {})
        if not (cfg.client_id and cfg.environment_url):
            return None
        base = f"https://login.microsoftonline.com/{cfg.tenant}/oauth2/v2.0"
        return OAuthConfig(f"{base}/authorize", f"{base}/token",
                           ["offline_access", f"{cfg.environment_url}/user_impersonation"], cfg.client_id)

    def missing(self, config: dict[str, Any], has_secret: Any, connected: bool) -> str | None:
        cfg = DataverseConfig.model_validate(config or {})
        if not cfg.environment_url or not cfg.client_id:
            return "enter the environment URL and client ID"
        return None if connected else "connect the account"

    def _api(self, ctx: CallContext) -> str:
        return DataverseConfig.model_validate(ctx.config or {}).environment_url + "/api/data/v9.2"

    def actions(self) -> dict[str, Action]:
        def query(ctx: CallContext, p: RowsQuery) -> dict[str, Any]:
            data = ctx.call("GET", f"{self._api(ctx)}/{p.table}", params={
                "$select": ",".join(p.select) or None, "$filter": p.filter or None, "$top": p.top},
                headers={"OData-MaxVersion": "4.0", "OData-Version": "4.0"})
            return {"rows": (data or {}).get("value", [])[:p.top]}

        def create(ctx: CallContext, p: RowCreate) -> dict[str, Any]:
            resp = ctx.raw("POST", f"{self._api(ctx)}/{p.table}", json_body=p.data,
                           headers={"OData-MaxVersion": "4.0", "OData-Version": "4.0"})
            return {"status": resp.status, "row_url": resp.headers.get("odata-entityid")}

        return {
            "query_rows": Action("query_rows", "Read rows of a table", "read", RowsQuery, query),
            "create_row": Action("create_row", "Create a row (asks first)", "write", RowCreate, create,
                                 lambda p: preview_fields(table=p.table, data=p.data)),
        }

    def health(self, ctx: CallContext) -> dict[str, Any]:
        who = ctx.call("GET", f"{self._api(ctx)}/WhoAmI")
        return {"ok": True, "user_id": who.get("UserId")}
