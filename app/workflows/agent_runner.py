"""Runs a workflow's agent task as a normal JARVIS conversation run (0.7.0).

The run appears in the dashboard like any chat ("Workflow: <name>"); its approvals are answered there. The
workflow task waits until the run has finished, the task's time is up, or STOP / cancel. Model usage is recorded
under request id wf_<run>_<task>, which is how the workflow's token and cost budgets see it.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from typing import Any

from ..providers.base import ChatMessage
from ..runs import TERMINAL


def make_agent_runner(services: Any, loop_ref: dict[str, Any]) -> Any:
    def run(*, prompt: str, untrusted: bool, request_id: str, cancel: Any, timeout_s: float, title: str) -> dict:
        from ..sessions import add_message, create_session
        from .engine import WorkflowError

        loop = loop_ref.get("loop")
        if loop is None or loop.is_closed():
            raise WorkflowError("unavailable", "JARVIS is not serving requests")
        s = services
        with s.db.transaction() as conn:
            session_id = create_session(conn, s.clock)
            add_message(conn, session_id=session_id, role="user", content=prompt, source="workflow",
                        request_id=request_id, clock=s.clock)
        run_id = "run_" + secrets.token_hex(8)
        s.hub.runs.create(run_id, session_id=session_id, request_id=request_id, goal=prompt[:500], input_mode="text",
                          language=None)

        async def turn() -> Any:
            # the same backpressure as a chat request: only as many tasks as the operating mode allows
            async with s.hub.resources.slot():
                with s.hub.workers.driving(run_id):
                    return await s.orchestrator.run_turn(
                        session_id=session_id, request_id=request_id, user_message=prompt,
                        history=[ChatMessage("user", prompt)],
                        idempotency_key=None, run_id=run_id, cancel=cancel, untrusted_input=untrusted)

        deadline = time.monotonic() + timeout_s
        future = asyncio.run_coroutine_threadsafe(turn(), loop)
        try:
            outcome = future.result(timeout=max(1.0, timeout_s))
        except TimeoutError:
            if cancel is not None:
                cancel.cancel("workflow_timeout")
            future.cancel()
            return {"state": "failed", "error_code": "timeout", "run_id": run_id, "reply": ""}
        except Exception as exc:  # noqa: BLE001 - provider failures etc.
            return {"state": "failed", "error_code": getattr(exc, "code", type(exc).__name__), "run_id": run_id,
                    "reply": ""}
        state = s.orchestrator.finalize(run_id, outcome, cancel)
        with s.db.transaction() as conn:
            add_message(conn, session_id=session_id, role="assistant", content=outcome.reply, source="system"
                        if outcome.reply_source != "provider" else s.providers.active().name, request_id=request_id,
                        clock=s.clock)
        # waiting for approvals in the dashboard: follow the run until it ends
        while (s.hub.runs.state(run_id) or state) not in TERMINAL:
            if cancel is not None and cancel.cancelled:
                return {"state": "cancelled", "error_code": "cancelled", "run_id": run_id, "reply": outcome.reply}
            if time.monotonic() > deadline:
                return {"state": "failed", "error_code": "timeout", "run_id": run_id, "reply": outcome.reply}
            time.sleep(1.0)
        final = s.hub.runs.state(run_id) or state
        return {"state": final, "error_code": outcome.error_code if final != "completed" else None,
                "run_id": run_id, "reply": outcome.reply}

    return run
