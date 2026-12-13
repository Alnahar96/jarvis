"""Workflow tools (0.7.0).

- list_workflows / workflow_status: read-only.
- create_workflow: always CONFIRM - the owner sees every task, the trigger and the budget before anything is saved
  (a saved workflow can later run unattended, so creating one is itself a sensitive action).
- start_workflow: starts a saved workflow (its sensitive tasks still wait for approval). Refused inside workflows
  (no workflow can start another one: loop protection).
- cancel_workflow_run: stops a run.
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from ..policy import Permission
from ..tool_errors import ToolError
from .common import hub, make
from .registry import ToolArgs, ToolContext, ToolSpec


class NoArgs(ToolArgs):
    pass


class StatusArgs(ToolArgs):
    run_id: str | None = Field(default=None, pattern=r"^wfr_[0-9a-f]{12}$")
    limit: int = Field(default=10, ge=1, le=50)


class CreateArgs(ToolArgs):
    definition: dict[str, Any] = Field(description="name, tasks [{id, kind: tool|integration|agent|wait|approval, "
                                                   "after, ...}], trigger, budget")
    enabled: bool = True


class StartArgs(ToolArgs):
    workflow_id: str = Field(pattern=r"^wf_[0-9a-f]{12}$")


class CancelArgs(ToolArgs):
    run_id: str = Field(pattern=r"^wfr_[0-9a-f]{12}$")


def _engine(ctx: ToolContext) -> Any:
    engine = getattr(hub(ctx), "workflows", None)
    if engine is None:
        raise ToolError("service_unavailable")
    return engine


def _fail(exc: Any) -> ToolError:
    return ToolError(f"workflow_{exc.code}", detail=exc.detail[:300])


def list_workflows(ctx: ToolContext, args: NoArgs) -> dict[str, Any]:
    return {"workflows": [{"id": w["id"], "name": w["name"], "enabled": w["enabled"], "trigger": w["trigger"],
                           "next_run_at": w["next_run_at"], "tasks": len(w["definition"]["tasks"])}
                          for w in _engine(ctx).workflows()]}


def workflow_status(ctx: ToolContext, args: StatusArgs) -> dict[str, Any]:
    from ..workflows.engine import WorkflowError

    engine = _engine(ctx)
    try:
        if args.run_id:
            run = engine.run(args.run_id, log_limit=30)
            for task in run["tasks"]:
                task.pop("output", None)  # outputs may contain third-party text; ask for them explicitly
            return run
    except WorkflowError as exc:
        raise _fail(exc) from None
    return {"runs": [{k: r[k] for k in ("id", "name", "status", "trigger", "progress", "created_at", "error")}
                     for r in engine.runs(limit=args.limit)]}


def create_workflow(ctx: ToolContext, args: CreateArgs) -> dict[str, Any]:
    from ..workflows.engine import WorkflowError

    if (ctx.request_id or "").startswith("wf_"):
        raise ToolError("workflow_not_allowed", detail="workflows cannot create workflows")
    try:
        saved = _engine(ctx).save(args.definition, enabled=args.enabled)
    except WorkflowError as exc:
        raise _fail(exc) from None
    return {"workflow_id": saved["id"], "name": saved["name"], "next_run_at": saved["next_run_at"]}


def start_workflow(ctx: ToolContext, args: StartArgs) -> dict[str, Any]:
    from ..workflows.engine import WorkflowError

    if (ctx.request_id or "").startswith("wf_"):
        raise ToolError("workflow_not_allowed", detail="workflows cannot start workflows")
    try:
        return {"run_id": _engine(ctx).start(args.workflow_id, trigger="agent")}
    except WorkflowError as exc:
        raise _fail(exc) from None


def cancel_workflow_run(ctx: ToolContext, args: CancelArgs) -> dict[str, Any]:
    from ..workflows.engine import WorkflowError

    try:
        run = _engine(ctx).cancel_run(args.run_id)
    except WorkflowError as exc:
        raise _fail(exc) from None
    return {"run_id": run["id"], "status": run["status"]}


def _create_preview(ctx: ToolContext, args: CreateArgs, lang: str) -> dict[str, Any]:
    from ..workflows.model import WorkflowDef

    try:
        d = WorkflowDef.model_validate(args.definition)
    except Exception as exc:  # noqa: BLE001 - shown as an error in the approval dialog
        raise ToolError("workflow_invalid_workflow", detail=str(exc)[:300]) from None
    tasks = []
    for t in d.tasks:
        what = {"tool": f"tool {t.tool} {t.args}", "integration": f"{t.service}.{t.action} {t.params}",
                "agent": f"agent: {(t.prompt or '')[:200]}", "wait": f"wait {t.seconds} s",
                "approval": f"ask the owner: {t.message or ''}"}[t.kind]
        tasks.append(f"{t.id}{' after ' + ', '.join(t.after) if t.after else ''}: {what}"[:400])
    return {"name": d.name, "trigger": d.trigger.model_dump(exclude_defaults=True) or {"type": "manual"},
            "tasks": tasks, "budget": d.budget.model_dump(), "enabled": args.enabled,
            "note": "steps that change something or use data from earlier steps still ask before they run"}


def _create_summary(ctx: ToolContext, args: CreateArgs, lang: str) -> str:
    name = str(args.definition.get("name", ""))[:80]
    text = {"en": "Save workflow '{n}'", "de": "Workflow '{n}' speichern", "ar": "حفظ سير العمل '{n}'"}
    return text.get(lang, text["en"]).format(n=name)


def specs() -> list[ToolSpec]:
    return [
        make("list_workflows", "Saved workflows (scheduled or event-triggered task sequences).", NoArgs,
             list_workflows, category="workflows", timeout_s=10),
        make("workflow_status", "Recent workflow runs, or one run's tasks, progress and log.", StatusArgs,
             workflow_status, category="workflows", timeout_s=10),
        make("create_workflow", "Save a workflow: tasks with dependencies (sequential or parallel), a trigger "
             "(manual, once, interval, daily, weekly, webhook, folder) and a budget. Always asks the owner first.",
             CreateArgs, create_workflow, permission=Permission.CONFIRM, mutating=True, summarize=_create_summary,
             preview=_create_preview, category="workflows", timeout_s=10),
        make("start_workflow", "Start a saved workflow now.", StartArgs, start_workflow,
             permission=Permission.ALLOW_WITH_INTENT, mutating=True, category="workflows", timeout_s=10,
             summarize=lambda ctx, a, lang: {"de": "Workflow starten", "ar": "بدء سير العمل"}.get(
                 lang, "Start workflow") + f": {a.workflow_id}"),
        make("cancel_workflow_run", "Stop a running workflow.", CancelArgs, cancel_workflow_run, mutating=True,
             category="workflows", timeout_s=10),
    ]
