"""GitHub and n8n connectors (0.7.0).

GitHub: REST API v3. Without a token: public repositories only (60 requests/hour per IP). With a fine-grained
personal access token (Settings -> Developer settings -> Fine-grained tokens; choose repositories and
"Issues: read/write", "Contents: read", "Pull requests: read"): private repositories and writing.
n8n: the n8n REST API (Settings -> n8n API -> create an API key) to list workflows/executions, and webhook triggers
(a workflow starting with a "Webhook" node). A local n8n (http://127.0.0.1:5678) keeps working in Private mode.
"""

from __future__ import annotations

import base64
import urllib.parse
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..base import Action, CallContext, Connector, Params, preview_fields
from ..errors import IntegrationError

GITHUB = "https://api.github.com"
REPO = r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$"


class GitHubConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rate_per_minute: float = Field(default=30, ge=1, le=300)


class RepoParams(Params):
    repo: str = Field(pattern=REPO, description="owner/name")


class IssueList(RepoParams):
    state: Literal["open", "closed", "all"] = "open"
    labels: str = Field(default="", max_length=200)
    max_results: int = Field(default=20, ge=1, le=100)


class IssueRead(RepoParams):
    number: int = Field(ge=1)
    comments: int = Field(default=20, ge=0, le=100)


class IssueCreate(RepoParams):
    title: str = Field(min_length=1, max_length=256)
    body: str = Field(default="", max_length=60000)
    labels: list[str] = Field(default_factory=list, max_length=20)


class IssueComment(RepoParams):
    number: int = Field(ge=1)
    body: str = Field(min_length=1, max_length=60000)


class FileRead(RepoParams):
    path: str = Field(min_length=1, max_length=400)
    ref: str | None = Field(default=None, max_length=100)

    @field_validator("path")
    @classmethod
    def _path(cls, value: str) -> str:
        if ".." in value.split("/") or value.startswith("/") or "\\" in value:
            raise ValueError("relative path inside the repository")
        return value


class MyRepos(Params):
    max_results: int = Field(default=30, ge=1, le=100)


class GitHubConnector(Connector):
    id = "github"
    title = "GitHub"
    group = "developer"
    auth = "token"
    hosts = ("api.github.com",)
    config_model = GitHubConfig
    optional_secrets = ("token",)  # public repositories work without
    per_minute = 30
    setup = "Optional: save a fine-grained personal access token for private repositories and writing."

    def auth_headers(self, ctx: CallContext) -> dict[str, str]:
        token = ctx.secret("token")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def actions(self) -> dict[str, Action]:
        def repo(ctx: CallContext, p: RepoParams) -> dict[str, Any]:
            r = ctx.call("GET", f"{GITHUB}/repos/{p.repo}")
            return {k: r.get(k) for k in ("full_name", "description", "private", "default_branch", "language",
                                          "stargazers_count", "open_issues_count", "updated_at", "html_url")}

        def my_repos(ctx: CallContext, p: MyRepos) -> dict[str, Any]:
            if not ctx.secret("token"):
                raise IntegrationError("auth_required", "listing your repositories needs a token")
            data = ctx.call("GET", f"{GITHUB}/user/repos", params={"per_page": p.max_results, "sort": "updated"})
            return {"repos": [{"name": r.get("full_name"), "private": r.get("private"), "updated": r.get("updated_at")}
                              for r in data or []]}

        def issues(ctx: CallContext, p: IssueList) -> dict[str, Any]:
            data = ctx.call("GET", f"{GITHUB}/repos/{p.repo}/issues", params={
                "state": p.state, "labels": p.labels or None, "per_page": p.max_results})
            return {"issues": [{"number": i.get("number"), "title": i.get("title"), "state": i.get("state"),
                                "author": (i.get("user") or {}).get("login"), "labels": [x.get("name") for x in
                                                                                       i.get("labels") or []],
                                "pull_request": "pull_request" in i, "updated": i.get("updated_at")}
                               for i in data or []]}

        def issue(ctx: CallContext, p: IssueRead) -> dict[str, Any]:
            i = ctx.call("GET", f"{GITHUB}/repos/{p.repo}/issues/{p.number}")
            comments = ctx.call("GET", f"{GITHUB}/repos/{p.repo}/issues/{p.number}/comments",
                                params={"per_page": p.comments}) if p.comments else []
            return {"number": i.get("number"), "title": i.get("title"), "state": i.get("state"),
                    "author": (i.get("user") or {}).get("login"), "body": (i.get("body") or "")[:20000],
                    "comments": [{"author": (c.get("user") or {}).get("login"), "body": (c.get("body") or "")[:4000]}
                                 for c in comments or []]}

        def read_file(ctx: CallContext, p: FileRead) -> dict[str, Any]:
            data = ctx.call("GET", f"{GITHUB}/repos/{p.repo}/contents/{urllib.parse.quote(p.path)}",
                            params={"ref": p.ref})
            if not isinstance(data, dict) or data.get("type") != "file":
                raise IntegrationError("bad_request", "not a file")
            if int(data.get("size") or 0) > 1_000_000:
                raise IntegrationError("too_large", "files above 1 MB are not read here")
            text = base64.b64decode(data.get("content") or "").decode("utf-8", errors="replace")
            return {"path": data.get("path"), "sha": data.get("sha"), "text": text[:100000]}

        def create(ctx: CallContext, p: IssueCreate) -> dict[str, Any]:
            i = ctx.call("POST", f"{GITHUB}/repos/{p.repo}/issues",
                         json_body={"title": p.title, "body": p.body, "labels": p.labels or None})
            return {"number": i.get("number"), "url": i.get("html_url")}

        def comment(ctx: CallContext, p: IssueComment) -> dict[str, Any]:
            c = ctx.call("POST", f"{GITHUB}/repos/{p.repo}/issues/{p.number}/comments", json_body={"body": p.body})
            return {"comment_url": c.get("html_url")}

        return {
            "repo_info": Action("repo_info", "Repository facts", "read", RepoParams, repo, untrusted=True),
            "my_repos": Action("my_repos", "Your repositories (needs a token)", "read", MyRepos, my_repos),
            "list_issues": Action("list_issues", "Issues and pull requests", "read", IssueList, issues),
            "read_issue": Action("read_issue", "One issue with comments", "read", IssueRead, issue),
            "read_file": Action("read_file", "A text file from a repository", "read", FileRead, read_file),
            "create_issue": Action("create_issue", "Open an issue (asks first)", "write", IssueCreate, create,
                                   lambda p: preview_fields(repository=p.repo, title=p.title, body=p.body,
                                                            labels=", ".join(p.labels))),
            "comment_issue": Action("comment_issue", "Comment on an issue or pull request (asks first)", "write",
                                    IssueComment, comment,
                                    lambda p: preview_fields(repository=p.repo, issue=p.number, comment=p.body)),
        }

    def health(self, ctx: CallContext) -> dict[str, Any]:
        if ctx.secret("token"):
            user = ctx.call("GET", f"{GITHUB}/user")
            return {"ok": True, "account": user.get("login"), "authenticated": True}
        limit = ctx.call("GET", f"{GITHUB}/rate_limit")
        core = (limit.get("resources") or {}).get("core") or {}
        return {"ok": True, "authenticated": False, "requests_left": core.get("remaining")}


class N8nConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str = Field(default="http://127.0.0.1:5678", max_length=300)
    rate_per_minute: float = Field(default=60, ge=1, le=600)

    @field_validator("base_url")
    @classmethod
    def _url(cls, value: str) -> str:
        parts = urllib.parse.urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query:
            raise ValueError("http(s)://host[:port]")
        return value.rstrip("/")


class N8nList(Params):
    max_results: int = Field(default=50, ge=1, le=250)
    active_only: bool = False


class N8nExecutions(Params):
    workflow_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{1,40}$")
    status: Literal["success", "error", "waiting", None] = None
    max_results: int = Field(default=20, ge=1, le=100)


class N8nTrigger(Params):
    path: str = Field(pattern=r"^[A-Za-z0-9_/-]{1,200}$", description="the Webhook node's path")
    payload: dict[str, Any] = Field(default_factory=dict)
    test: bool = Field(default=False, description="use the test URL (workflow open in the editor)")


class N8nConnector(Connector):
    id = "n8n"
    title = "n8n"
    group = "automation"
    auth = "api_key"
    config_model = N8nConfig
    optional_secrets = ("api_key",)  # needed for listing, not for webhook triggers
    setup = "Base URL of your n8n (default http://127.0.0.1:5678); save an n8n API key to list workflows."

    def allowed_hosts(self, config: dict[str, Any]) -> tuple[str, ...]:
        url = N8nConfig.model_validate(config or {}).base_url
        return (urllib.parse.urlsplit(url).hostname or "",)

    def auth_headers(self, ctx: CallContext) -> dict[str, str]:
        key = ctx.secret("api_key")
        return {"X-N8N-API-KEY": str(key)} if key else {}

    def _base(self, ctx: CallContext) -> str:
        return N8nConfig.model_validate(ctx.config or {}).base_url

    def _need_key(self, ctx: CallContext) -> None:
        if not ctx.secret("api_key"):
            raise IntegrationError("auth_required", "save the n8n API key")

    def actions(self) -> dict[str, Action]:
        def workflows(ctx: CallContext, p: N8nList) -> dict[str, Any]:
            self._need_key(ctx)
            data = ctx.call("GET", f"{self._base(ctx)}/api/v1/workflows", params={
                "limit": p.max_results, "active": "true" if p.active_only else None})
            return {"workflows": [{"id": w.get("id"), "name": w.get("name"), "active": w.get("active"),
                                   "updated": w.get("updatedAt")} for w in (data or {}).get("data", [])]}

        def executions(ctx: CallContext, p: N8nExecutions) -> dict[str, Any]:
            self._need_key(ctx)
            data = ctx.call("GET", f"{self._base(ctx)}/api/v1/executions", params={
                "workflowId": p.workflow_id, "status": p.status, "limit": p.max_results})
            return {"executions": [{"id": e.get("id"), "workflow": e.get("workflowId"), "status": e.get("status"),
                                    "started": e.get("startedAt"), "finished": e.get("stoppedAt")}
                                   for e in (data or {}).get("data", [])]}

        def trigger(ctx: CallContext, p: N8nTrigger) -> dict[str, Any]:
            prefix = "webhook-test" if p.test else "webhook"
            resp = ctx.client.request("POST", f"{self._base(ctx)}/{prefix}/{p.path.strip('/')}", json_body=p.payload,
                                      idempotency_key=ctx.idempotency_key)
            answer: Any = resp.json() if "json" in resp.headers.get("content-type", "") else resp.text()[:4000]
            return {"status": resp.status, "answer": answer}

        return {
            "list_workflows": Action("list_workflows", "Workflows (needs the API key)", "read", N8nList, workflows),
            "list_executions": Action("list_executions", "Recent executions (needs the API key)", "read",
                                      N8nExecutions, executions),
            "trigger_webhook": Action("trigger_webhook", "Start a workflow through its Webhook node (asks first)",
                                      "send", N8nTrigger, trigger,
                                      lambda p: preview_fields(webhook=("test " if p.test else "") + p.path,
                                                               payload=p.payload)),
        }

    def health(self, ctx: CallContext) -> dict[str, Any]:
        base = self._base(ctx)
        if ctx.secret("api_key"):
            data = ctx.call("GET", f"{base}/api/v1/workflows", params={"limit": 1})
            return {"ok": True, "authenticated": True, "workflows_visible": len((data or {}).get("data", []))}
        resp = ctx.client.request("GET", f"{base}/healthz")
        return {"ok": resp.status == 200, "authenticated": False, "detail": "reachable (no API key saved)"}
