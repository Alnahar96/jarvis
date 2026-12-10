"""Agent definitions: responsibilities, explicit tool permissions, limits and I/O contracts.

Every agent runs through the same bounded tool loop and the same server-side policy. An agent's tool list
can only NARROW what the policy allows; it never grants anything the permission matrix denies.
No agent has a tool to call another agent (no recursion), files, shell, browser or network access.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

AgentName = Literal["orchestrator", "personal_assistant", "memory", "research", "study", "developer"]
DELEGATE_AGENTS = ("personal_assistant", "memory", "research", "study", "developer")


@dataclass(frozen=True)
class AgentSpec:
    name: str
    titles: dict[str, str]
    responsibilities: str
    allowed_tools: frozenset[str]
    instructions: str
    timeout_s: float
    max_invocations: int = 1
    needs_real_provider: bool = False
    unavailable_capabilities: tuple[str, ...] = field(default_factory=tuple)

    def title(self, lang: str) -> str:
        return self.titles.get(lang, self.titles["en"])

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "titles": self.titles,
            "responsibilities": self.responsibilities,
            "allowed_tools": sorted(self.allowed_tools),
            "timeout_s": self.timeout_s,
            "max_invocations_per_turn": self.max_invocations,
            "needs_real_provider": self.needs_real_provider,
            "unavailable_capabilities": list(self.unavailable_capabilities),
        }


AGENTS: dict[str, AgentSpec] = {
    "orchestrator": AgentSpec(
        name="orchestrator",
        titles={"en": "Orchestrator", "de": "Orchestrator", "ar": "المنسّق"},
        responsibilities=("Identifies intent, chooses agents, retrieves authorized memories once, delegates up to "
                          "the configured number of subtasks sequentially, combines answers, records the outcome."),
        allowed_tools=frozenset({"route_request"}),
        instructions="",
        timeout_s=10.0,
    ),
    "personal_assistant": AgentSpec(
        name="personal_assistant",
        titles={"en": "Personal assistant", "de": "Persönlicher Assistent", "ar": "المساعد الشخصي"},
        responsibilities="Time, tasks and reminders (tasks with due dates), notes, general conversation.",
        allowed_tools=frozenset({"get_time", "create_task", "list_tasks", "complete_task", "save_note",
                                 "list_notes", "delete_note", "clear_history", "search_memory", "save_memory"}),
        instructions=("You are the Personal Assistant agent. Handle tasks, reminders (tasks with a due_at), time "
                      "questions, notes and everyday conversation. A reminder is a task with a due date; JARVIS "
                      "cannot send notifications while closed - say so if asked."),
        timeout_s=45.0,
    ),
    "memory": AgentSpec(
        name="memory",
        titles={"en": "Memory agent", "de": "Gedächtnis-Agent", "ar": "وكيل الذاكرة"},
        responsibilities="Searches, saves (with consent) and forgets memories and notes on explicit request.",
        allowed_tools=frozenset({"search_memory", "list_memories", "save_memory", "forget_memory", "save_note",
                                 "list_notes", "delete_note"}),
        instructions=("You are the Memory agent. Save memories only when the user explicitly asks. Forgetting "
                      "always needs the user's confirmation. Report exactly what was found; never invent memories."),
        timeout_s=30.0,
    ),
    "research": AgentSpec(
        name="research",
        titles={"en": "Research agent", "de": "Recherche-Agent", "ar": "وكيل البحث"},
        responsibilities=("Answers questions from saved memories/notes and general model knowledge. Web search is "
                          "NOT configured in this release."),
        allowed_tools=frozenset({"search_memory", "list_memories", "list_notes"}),
        instructions=("You are the Research agent. You have NO internet or web search access in this release. "
                      "Start by saying that live web research is not available. Then answer from the saved "
                      "memories/notes (cite them as 'memory #id') and from general knowledge, clearly labelled "
                      "'general knowledge, not verified, no sources'. Never invent sources, URLs, quotes or data."),
        timeout_s=45.0,
        needs_real_provider=True,
        unavailable_capabilities=("web_search",),
    ),
    "study": AgentSpec(
        name="study",
        titles={"en": "Study agent", "de": "Lern-Agent", "ar": "وكيل الدراسة"},
        responsibilities="Study plans (as tasks with due dates), explanations, quizzes, exam preparation.",
        allowed_tools=frozenset({"get_time", "create_task", "list_tasks", "complete_task", "search_memory",
                                 "save_memory"}),
        instructions=("You are the Study agent. Explain concepts clearly, create short quizzes, and turn study "
                      "plans into tasks with ISO due dates when the user asks for a plan. Keep plans realistic."),
        timeout_s=45.0,
        needs_real_provider=True,
    ),
    "developer": AgentSpec(
        name="developer",
        titles={"en": "Developer agent", "de": "Entwickler-Agent", "ar": "وكيل البرمجة"},
        responsibilities=("Explains, reviews and writes code the user pastes. No file access, no code execution, "
                          "no repository access."),
        allowed_tools=frozenset({"search_memory", "save_memory", "list_memories"}),
        instructions=("You are the Developer agent. You cannot read files, run code, access repositories or the "
                      "internet. Work only with code in the conversation. Never claim you executed or tested "
                      "anything; suggest how the user can test it."),
        timeout_s=45.0,
        needs_real_provider=True,
        unavailable_capabilities=("file_access", "code_execution", "repository_access"),
    ),
}

# Which agent owns a tool proposed by the deterministic fake provider (offline routing).
FAKE_TOOL_OWNER = {
    "get_time": "personal_assistant", "create_task": "personal_assistant", "list_tasks": "personal_assistant",
    "complete_task": "personal_assistant", "clear_history": "personal_assistant",
    "save_note": "memory", "list_notes": "memory", "delete_note": "memory", "search_memory": "memory",
    "list_memories": "memory", "save_memory": "memory", "forget_memory": "memory",
}


# ------------------------------------------------------------------ structured contracts
class Subtask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent: Literal["personal_assistant", "memory", "research", "study", "developer"]
    task: str = Field(min_length=1, max_length=500)


class RoutePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subtasks: list[Subtask] = Field(min_length=1, max_length=3)


class AgentRequest(BaseModel):
    """Input contract for one delegated agent run."""

    model_config = ConfigDict(extra="forbid")
    agent: str
    task: str
    language: str
    session_id: str
    request_id: str
    memory_ids: list[int] = Field(default_factory=list)


class AgentResult(BaseModel):
    """Output contract for one delegated agent run (exposed to the UI agent activity panel)."""

    model_config = ConfigDict(extra="forbid")
    agent: str
    title: str
    task: str
    status: Literal["ok", "partial", "error", "limited", "skipped"]
    reply: str
    error_code: str | None = None
    duration_ms: int
    provider_calls: int
    actions: int


ROUTE_TOOL: dict[str, Any] = {
    "name": "route_request",
    "description": "Choose the specialist agent(s) that should handle the user's message (max 3 subtasks).",
    "input_schema": RoutePlan.model_json_schema(),
}
