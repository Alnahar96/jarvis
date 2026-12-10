"""0.4: tools of the execution engine itself (no side effects outside JARVIS's own run records)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..policy import Permission
from ..tool_errors import ToolError
from .common import hub, make
from .registry import ToolArgs, ToolContext


class PlanStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    status: Literal["pending", "in_progress", "done", "failed", "skipped"] = "pending"


class UpdatePlanArgs(ToolArgs):
    steps: list[PlanStep] = Field(min_length=1, max_length=12)
    reason: str | None = Field(default=None, max_length=300)


def update_plan(ctx: ToolContext, args: UpdatePlanArgs) -> dict[str, Any]:
    """Record (or revise) the structured plan of the current run. Shown in the timeline; changes nothing else."""
    if not ctx.run_id:
        raise ToolError("no_active_run")
    runs = hub(ctx).runs
    row = runs.row(ctx.run_id)
    if row is None:
        raise ToolError("no_active_run")
    import json

    plan = json.loads(row["plan_json"]) if row.get("plan_json") else {}
    previous = plan.get("model_plan") or {}
    version = int(previous.get("version", 0)) + 1
    plan["model_plan"] = {"version": version, "reason": args.reason,
                          "steps": [s.model_dump() for s in args.steps]}
    runs.set_plan(ctx.run_id, plan)
    if version > 1:
        runs.event(ctx.run_id, "replan", status=str(version), detail={"reason": args.reason,
                                                                      "steps": len(args.steps)})
    return {"recorded": True, "version": version, "steps": len(args.steps),
            "done": sum(1 for s in args.steps if s.status == "done")}


def specs() -> list[Any]:
    return [
        make("update_plan", "Record or revise the step-by-step plan of the current task (title + status per step). "
             "Call it first for multi-step objectives and again when the plan changes or a step fails.",
             UpdatePlanArgs, update_plan, permission=Permission.ALLOW, category="core", timeout_s=10.0),
    ]
