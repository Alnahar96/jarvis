"""Resumable execution state for runs (0.4).

The orchestrator's bounded loop (model proposes -> policy decides -> tools execute -> results go back) is
checkpointed into `runs.engine_json` after every round. That is what makes a run continue

- after the owner decides on approvals (the pending results are replaced by the real outcomes),
- after a pause (owner, request deadline) and
- after an application restart (in-flight runs become `paused` with reason `interrupted`).

Everything stored here is local (SQLite). Provider-specific data such as Gemini thought signatures travels in the
`meta` fields unchanged, so a resumed conversation is the same conversation for the model.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from .providers.base import ChatMessage, RoundTrace, ToolCall, ToolResult

STATE_VERSION = 1


# ---------------------------------------------------------------------- (de)serialization
def _call_to(c: ToolCall) -> dict[str, Any]:
    return {"id": c.id, "name": c.name, "arguments": c.arguments, "meta": c.meta}


def _call_from(d: dict[str, Any]) -> ToolCall:
    return ToolCall(id=str(d.get("id")), name=d.get("name"), arguments=d.get("arguments"), meta=d.get("meta"))


def _result_to(r: ToolResult) -> dict[str, Any]:
    return asdict(r)


def _result_from(d: dict[str, Any]) -> ToolResult:
    return ToolResult(call_id=str(d["call_id"]), name=d["name"], arguments=d.get("arguments") or {},
                      status=d["status"], output=d.get("output"), error_code=d.get("error_code"),
                      approval=d.get("approval"))


def round_to(r: RoundTrace) -> dict[str, Any]:
    return {"calls": [_call_to(c) for c in r.calls], "results": [_result_to(x) for x in r.results],
            "text": r.text, "meta": r.meta}


def round_from(d: dict[str, Any]) -> RoundTrace:
    return RoundTrace(calls=tuple(_call_from(c) for c in d.get("calls", [])),
                      results=tuple(_result_from(x) for x in d.get("results", [])),
                      text=d.get("text"), meta=d.get("meta"))


def signature(name: Any, arguments: Any) -> str:
    """Stable identity of a proposed call (tool + canonical arguments) for loop protection."""
    try:
        body = json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        body = repr(arguments)
    return hashlib.sha256(f"{name}\x00{body}".encode()).hexdigest()[:24]


@dataclass
class LoopState:
    """One agent's bounded loop, as far as it got."""

    agent: str | None
    task: str
    history: list[ChatMessage]
    rounds: list[RoundTrace] = field(default_factory=list)
    round_no: int = 0
    provider_calls: int = 0
    tokens: int = 0
    untrusted: bool = False
    seen: dict[str, dict[str, int]] = field(default_factory=dict)  # signature -> {"ok": n, "failed": n}
    failed_rounds: int = 0          # consecutive rounds in which every call failed or was refused
    replans: int = 0
    notes: list[str] = field(default_factory=list)  # engine notes for the model (system prompt)
    in_flight: list[dict[str, Any]] = field(default_factory=list)  # calls being executed (restart safety)
    actions: list[dict[str, Any]] = field(default_factory=list)    # public action records of this loop
    # 0.5: calls whose real outcome is uncertain (crash, partial batch, unconfirmed cancel). Repeating one of
    # these - or any desktop action after an uncertain desktop action - needs a fresh approval.
    uncertain: dict[str, str] = field(default_factory=dict)        # signature -> outcome (partial / unknown)
    uncertain_desktop: bool = False
    op_seq: int = 0
    plan_nudged: bool = False

    @property
    def results(self) -> list[ToolResult]:
        return [r for trace in self.rounds for r in trace.results]

    def to_json(self) -> dict[str, Any]:
        return {"agent": self.agent, "task": self.task,
                "history": [{"role": m.role, "content": m.content} for m in self.history],
                "rounds": [round_to(r) for r in self.rounds], "round_no": self.round_no,
                "provider_calls": self.provider_calls, "tokens": self.tokens, "untrusted": self.untrusted,
                "seen": self.seen, "failed_rounds": self.failed_rounds, "replans": self.replans,
                "notes": self.notes[-6:], "in_flight": self.in_flight, "actions": self.actions[-60:],
                "uncertain": self.uncertain, "uncertain_desktop": self.uncertain_desktop, "op_seq": self.op_seq,
                "plan_nudged": self.plan_nudged}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> LoopState:
        return cls(agent=d.get("agent"), task=d.get("task", ""),
                   history=[ChatMessage(m["role"], m["content"]) for m in d.get("history", [])],
                   rounds=[round_from(r) for r in d.get("rounds", [])], round_no=int(d.get("round_no", 0)),
                   provider_calls=int(d.get("provider_calls", 0)), tokens=int(d.get("tokens", 0)),
                   untrusted=bool(d.get("untrusted")), seen=dict(d.get("seen") or {}),
                   failed_rounds=int(d.get("failed_rounds", 0)), replans=int(d.get("replans", 0)),
                   notes=list(d.get("notes") or []), in_flight=list(d.get("in_flight") or []),
                   actions=list(d.get("actions") or []), uncertain=dict(d.get("uncertain") or {}),
                   uncertain_desktop=bool(d.get("uncertain_desktop")), op_seq=int(d.get("op_seq", 0)),
                   plan_nudged=bool(d.get("plan_nudged")))

    def pending_approval_ids(self) -> list[str]:
        if not self.rounds:
            return []
        return [str(r.approval.get("id")) for r in self.rounds[-1].results
                if r.status == "pending_approval" and r.approval and r.approval.get("id")]


@dataclass
class EngineState:
    """A whole run: the routed subtasks, which one is active, and what earlier ones produced."""

    session_id: str
    request_id: str
    user_message: str
    lang: str
    reply_language: str | None
    idempotency_key: str | None
    subtasks: list[list[str]]
    route: dict[str, Any] | None = None
    memory_block: str | None = None
    memory_untrusted: bool = False
    memories_used: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, str]] = field(default_factory=list)   # bounded chat history at the start
    index: int = 0
    loop: LoopState | None = None
    agent_results: list[dict[str, Any]] = field(default_factory=list)
    replies: list[dict[str, Any]] = field(default_factory=list)   # [{"agent", "title", "reply", "source"}]
    invocations: dict[str, int] = field(default_factory=dict)
    provider_calls: int = 0
    tokens: int = 0
    rounds: int = 0
    active_seconds: float = 0.0
    artifacts: list[str] = field(default_factory=list)
    partial: bool = False
    error_code: str | None = None
    version: int = STATE_VERSION

    def to_json(self) -> dict[str, Any]:
        data = {k: v for k, v in asdict(self).items() if k != "loop"}
        data["loop"] = self.loop.to_json() if self.loop is not None else None
        return data

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> EngineState:
        if int(d.get("version", 0)) != STATE_VERSION:
            raise ValueError("unsupported_engine_state")
        loop = d.get("loop")
        fields_ = {k: v for k, v in d.items() if k in cls.__dataclass_fields__ and k != "loop"}
        state = cls(**fields_)
        state.loop = LoopState.from_json(loop) if loop else None
        return state

    def done(self) -> bool:
        return self.index >= len(self.subtasks)


# ---------------------------------------------------------------------- reports
_VPATH = re.compile(r"^[\w .\-]{1,64}/[^\x00]{1,400}$")
_ARTIFACT_KEYS = ("output", "path", "file", "zip", "report", "document", "saved_as", "target", "created")
_ARTIFACT_TOOLS = frozenset({
    "generate_document", "create_report", "create_research_report", "create_project_report", "create_zip",
    "write_text_file", "download_file", "copy_file", "move_file", "rename_file", "extract_archive",
    "apply_code_change", "create_folder", "organize_folder",
})


def artifacts_of(tool: str, output: dict[str, Any] | None) -> list[str]:
    """Virtual paths of files a successful tool call created or changed."""
    if not output or tool not in _ARTIFACT_TOOLS:
        return []
    found: list[str] = []
    for key in _ARTIFACT_KEYS:
        value = output.get(key)
        if isinstance(value, str) and _VPATH.match(value) and value not in found:
            found.append(value)
        elif isinstance(value, dict):
            inner = value.get("path")
            if isinstance(inner, str) and _VPATH.match(inner) and inner not in found:
                found.append(inner)
    return found[:20]


def build_report(run: dict[str, Any], events: list[dict[str, Any]], state: EngineState | None,
                 final_reply: str | None) -> dict[str, Any]:
    """What happened, from tool results and the timeline only (never from the model's wording)."""
    actions: list[dict[str, Any]] = []
    for e in events:
        if e.get("kind") != "tool" or e.get("tool") == "update_plan":  # plan bookkeeping is not an action
            continue
        detail: dict[str, Any] = {}
        if e.get("detail"):
            try:
                detail = json.loads(e["detail"])
            except (TypeError, ValueError):
                detail = {}
        actions.append({"tool": e.get("tool"), "status": e.get("status"), "agent": e.get("agent"),
                        "verified": detail.get("verified"), "error": detail.get("error"),
                        "after_approval": bool(detail.get("after_approval"))})
    artifacts: list[str] = list(state.artifacts) if state is not None else []
    for e in events:  # results of approved actions are recorded in the timeline
        if e.get("kind") == "artifact" and e.get("detail") and e["detail"] not in artifacts:
            artifacts.append(e["detail"])
    ok = sum(1 for a in actions if a["status"] == "ok")
    failed = [a for a in actions if a["status"] in ("error", "denied")]
    verified = sum(1 for a in actions if a["verified"] is True)
    approvals = [e for e in events if e.get("kind") == "approval_decided"]
    replans = sum(1 for e in events if e.get("kind") == "replan")
    return {
        "objective": run.get("goal"),
        "state": run.get("state"),
        "error_code": run.get("error_code"),
        "plan": json.loads(run["plan_json"]) if run.get("plan_json") else None,
        "summary": (final_reply or "")[:1200],
        "actions": {"total": len(actions), "ok": ok, "verified": verified, "failed": len(failed)},
        "failures": [{"tool": a["tool"], "status": a["status"], "error": a["error"]} for a in failed][:20],
        "approvals": {"decided": len(approvals),
                      "approved": sum(1 for e in approvals if e.get("status") == "approved"),
                      "rejected": sum(1 for e in approvals if e.get("status") == "rejected")},
        "artifacts": artifacts[:30],
        "replans": replans,
        "resumes": run.get("resume_count", 0),
        "provider_calls": run.get("provider_calls", 0),
        "tokens": run.get("tokens", 0),
        "rounds": run.get("rounds", 0),
        "started_at": run.get("created_at"),
        "finished_at": run.get("finished_at") or run.get("updated_at"),
        "limitations": sorted({a["error"] for a in failed if a["error"]})[:12],
    }
