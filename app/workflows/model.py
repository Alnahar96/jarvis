"""Workflow definitions (0.7.0): tasks with dependencies, triggers, budgets. Pure validation, no side effects."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TASK_ID = r"^[a-z][a-z0-9_]{0,39}$"
TEMPLATE = re.compile(r"\{\{\s*([a-z_]+(?:\.[A-Za-z0-9_]+)*)\s*\}\}")
MAX_TASKS = 50


class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_seconds: int = Field(default=1800, ge=10, le=24 * 3600, description="wall-clock time for the whole run")
    max_tokens: int = Field(default=50_000, ge=0, le=5_000_000, description="model tokens (agent tasks)")
    max_cost_usd: float = Field(default=0.0, ge=0, le=100, description="billed model cost; 0 = no paid usage")
    max_task_runs: int = Field(default=100, ge=1, le=1000, description="task executions incl. retries")


class TaskDef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=TASK_ID)
    name: str = Field(default="", max_length=120)
    kind: Literal["tool", "integration", "agent", "wait", "approval"]
    after: list[str] = Field(default_factory=list, max_length=MAX_TASKS)
    # tool
    tool: str | None = Field(default=None, max_length=64)
    args: dict[str, Any] = Field(default_factory=dict)
    # integration (sugar for integration_read / integration_write)
    service: str | None = Field(default=None, max_length=40)
    action: str | None = Field(default=None, max_length=40)
    params: dict[str, Any] = Field(default_factory=dict)
    # agent
    prompt: str | None = Field(default=None, max_length=8000)
    # wait
    seconds: float | None = Field(default=None, ge=0, le=24 * 3600)
    # approval
    message: str | None = Field(default=None, max_length=1000)
    retries: int = Field(default=0, ge=0, le=3, description="only for tasks that change nothing")
    timeout_s: float = Field(default=300, ge=1, le=6 * 3600)

    @model_validator(mode="after")
    def _fields(self) -> TaskDef:
        need = {"tool": self.tool, "integration": self.service and self.action, "agent": self.prompt,
                "wait": self.seconds is not None, "approval": True}
        if not need[self.kind]:
            raise ValueError(f"task {self.id}: missing fields for kind {self.kind}")
        return self

    def templates(self) -> list[str]:
        text = " ".join(str(v) for v in (self.args, self.params, self.prompt, self.message) if v)
        return TEMPLATE.findall(text)


class Trigger(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["manual", "once", "interval", "daily", "weekly", "webhook", "folder"] = "manual"
    at: str | None = Field(default=None, description="once: ISO date-time (local time if no offset)")
    minutes: int | None = Field(default=None, ge=5, le=7 * 24 * 60, description="interval: at least 5 minutes")
    time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="daily/weekly HH:MM")
    days: list[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]] = Field(default_factory=list)
    hook_id: str | None = Field(default=None, max_length=40, description="webhook: id of an inbound webhook")
    folder: str | None = Field(default=None, max_length=500, description="folder: virtual path of an authorized folder")
    pattern: str = Field(default="*", max_length=60)

    @model_validator(mode="after")
    def _fields(self) -> Trigger:
        t = self.type
        if t == "once":
            if not self.at:
                raise ValueError("once: 'at' required")
            datetime.fromisoformat(self.at)
        if t == "interval" and not self.minutes:
            raise ValueError("interval: 'minutes' required")
        if t in ("daily", "weekly") and not self.time:
            raise ValueError(f"{t}: 'time' required")
        if t == "weekly" and not self.days:
            raise ValueError("weekly: 'days' required")
        if t == "webhook" and not self.hook_id:
            raise ValueError("webhook: 'hook_id' required")
        if t == "folder" and not self.folder:
            raise ValueError("folder: 'folder' required")
        return self


class WorkflowDef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    tasks: list[TaskDef] = Field(min_length=1, max_length=MAX_TASKS)
    trigger: Trigger = Field(default_factory=Trigger)
    budget: Budget = Field(default_factory=Budget)
    max_parallel: int = Field(default=2, ge=1, le=8, description="upper bound; the operating mode may allow fewer")
    on_failure: Literal["stop", "continue"] = "stop"
    max_runs_per_hour: int = Field(default=12, ge=1, le=120, description="loop protection for triggers")

    @field_validator("tasks")
    @classmethod
    def _graph(cls, tasks: list[TaskDef]) -> list[TaskDef]:
        ids = [t.id for t in tasks]
        if len(set(ids)) != len(ids):
            raise ValueError("task ids must be unique")
        known = set(ids)
        for task in tasks:
            for dep in task.after:
                if dep not in known:
                    raise ValueError(f"task {task.id}: unknown dependency {dep}")
                if dep == task.id:
                    raise ValueError(f"task {task.id} depends on itself")
            for ref in task.templates():
                parts = ref.split(".")
                if parts[0] == "tasks":
                    if len(parts) < 3 or parts[1] not in known:
                        raise ValueError(f"task {task.id}: template {ref} names no task")
                    if parts[1] not in _ancestors(task.id, tasks):
                        raise ValueError(f"task {task.id}: {parts[1]} must run before it (add it to 'after')")
                elif parts[0] != "trigger":
                    raise ValueError(f"task {task.id}: unknown template {ref}")
        order = topological(tasks)
        if order is None:
            raise ValueError("the tasks form a cycle")
        return tasks


def topological(tasks: list[TaskDef]) -> list[str] | None:
    deps = {t.id: set(t.after) for t in tasks}
    order: list[str] = []
    ready = sorted(i for i, d in deps.items() if not d)
    while ready:
        current = ready.pop(0)
        order.append(current)
        for other, d in deps.items():
            if current in d:
                d.discard(current)
                if not d and other not in order and other not in ready:
                    ready.append(other)
    return order if len(order) == len(tasks) else None


def _ancestors(task_id: str, tasks: list[TaskDef]) -> set[str]:
    by_id = {t.id: t for t in tasks}
    seen: set[str] = set()
    stack = list(by_id[task_id].after) if task_id in by_id else []
    while stack:
        current = stack.pop()
        if current in seen or current not in by_id:
            continue
        seen.add(current)
        stack.extend(by_id[current].after)
    return seen
