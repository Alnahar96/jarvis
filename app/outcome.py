"""Objective-level outcome of a run (0.5, audit finding AUDIT-001).

A run's lifecycle state ("completed", "failed", ...) used to be derived from tool results: one successful call and
no failures meant "completed". That is not evidence that the owner's objective was achieved. This module decides
the *outcome* from checkable evidence:

Requirements (what must be true at the end):
  1. Deliverables named by the owner in the request ("... save it as summary.pdf").
  2. Deliverables and acceptance criteria the model declared with update_plan (structured, machine-checkable:
     file_exists, file_contains, file_absent, folder_file_count). Free-text criteria cannot be checked.
  3. Explicit commands the offline grammar parsed from the request (each must have succeeded).
  4. The model's own plan: steps not marked done/skipped are unfinished.
  5. No unresolved failure: a failed or refused call counts as resolved only if a LATER successful call performed
     the same operation - same tool and the same affected resources or normalized arguments (app/opident.py).
     A successful write of file B never settles a failed write of file A (0.5.1).

Evidence is gathered by JARVIS itself (files exist in authorized folders, were written during this run, are
well-formed files of their format - parsed and, for Office files, structurally checked (app/files/validate.py) -
and contain the expected text) - never from the model's wording. Format validity is not content correctness: the
report keeps "format" and "content" apart, and a criterion that cannot be checked is never counted as met.

Outcomes:
  CANCELLED            the owner or STOP ended the run.
  UNKNOWN_OUTCOME      an action's real effect is uncertain (crash, unconfirmed stop), or the run changed things
                       but there was nothing checkable to verify the objective against.
  BLOCKED              the objective cannot be finished without the owner (rejected/expired approval, permission
                       off, folder not authorized, provider missing, emergency stop).
  FAILED               nothing toward the objective succeeded.
  PARTIALLY_COMPLETED  something succeeded, but a requirement is unmet or a failure is unresolved.
  COMPLETED            every requirement was checked and met.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from .opident import settles

OUTPUT_EXTS = ("pdf", "docx", "md", "txt", "csv", "xlsx", "zip", "html", "json", "pptx")
_EXT = r"\.(?:" + "|".join(OUTPUT_EXTS) + r")"
# Unquoted: one token without spaces ("summary.pdf", "jarvis-output/summary.pdf"); quoted: may contain spaces.
_FILE = r"(?:[\"'“„«]([^\"'”“»\n]{1,120}?" + _EXT + r")[\"'”“»]|([\w\-./\\]{1,120}?" + _EXT + r"))(?![\w.])"
# A file name right after an output marker: "save it as X.pdf", "export to X.docx", "als X.pdf speichern",
# "احفظه باسم X.pdf". File names after "read", "from", "summarize" are inputs and are not matched.
_DELIVERABLE = re.compile(
    r"(?:\bsave(?:\s+it)?\s+as|\bsaved\s+as|\bexport(?:\s+it)?\s+(?:as|to)|\bwrite(?:\s+it)?\s+(?:to|into)|"
    r"\bnamed|\bcalled|\bcreate|\bgenerate|\bals|\bunter\s+dem\s+namen|\bnamens|\berstelle|"
    r"باسم|كملف|في\s+ملف|أنشئ|انشئ)\s+" + _FILE, re.IGNORECASE)

# Sequencing words: a request with several steps ("move the PDFs, then zip the folder"). Such a request is only
# COMPLETED with checkable requirements or a recorded plan - one verified action cannot cover several steps.
_MULTI_STEP = re.compile(
    r"\b(?:then|after\s+that|afterwards|finally|and\s+also|as\s+well\s+as|dann|danach|anschlie(?:ß|ss)end|"
    r"au(?:ß|ss)erdem|und\s+auch|zum\s+schluss)\b|ثم|بعد\s+ذلك|وبعدها|وأيضا|وأيضًا|كذلك|(?:^|\n)\s*2[.)]",
    re.IGNORECASE)


def multi_step(goal: str) -> bool:
    return bool(_MULTI_STEP.search(goal or ""))


BLOCKING_CODES = frozenset({
    "rejected_by_owner", "approval_expired", "scope_off", "scope_off:FILE_WRITE", "tool_off", "folder_not_authorized",
    "path_not_authorized", "provider_not_configured", "real_provider_required", "emergency_stop_active",
    "emergency_stop", "budget_exceeded", "daily_budget_exceeded", "external_transfer_not_allowed",
    "external_ai_not_allowed", "desktop_unavailable", "code_execution_unavailable", "permission_denied",
    "tool_disabled", "folder_not_trusted_for_code",
})
# Engine bookkeeping refusals: they protect the run, they are not failures of the objective by themselves.
ENGINE_REFUSALS = frozenset({"repeated_call", "repeated_failed_call", "too_many_calls", "replan_limit",
                             "agent_not_permitted"})


def deliverables_from_request(goal: str) -> list[str]:
    found: list[str] = []
    for match in _DELIVERABLE.finditer(goal or ""):
        name = (match.group(1) or match.group(2) or "").strip().replace("\\", "/")
        if name and name not in found:
            found.append(name)
    return found[:6]


def _blocking(code: str | None) -> bool:
    if not code:
        return False
    return code in BLOCKING_CODES or code.startswith(("scope_off", "tool_off", "budget_", "folder_"))


def _parse_ts(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class Assessor:
    def __init__(self, hub: Any, strong: Any = None) -> None:
        self.hub = hub
        self._written: set[str] = set()
        # strong(tool) -> True when a successful result of that tool is itself proof of the change
        # (database tools: the change committed atomically with the result)
        self.strong = strong or (lambda tool: False)

    # ------------------------------------------------------------------ evidence
    def _resolve(self, virtual: str, artifacts: list[str]) -> Any:
        """Virtual path (folder-label/...) or a bare file name that one of this run's artifacts carries."""
        guard = self.hub.guard
        candidates = [virtual]
        if "/" not in virtual.strip("/"):
            candidates += [a for a in artifacts if PurePosixPath(a).name.lower() == virtual.lower()]
        for candidate in candidates:
            try:
                return guard.resolve(candidate, must_exist=False)
            except Exception:  # noqa: BLE001 - not an authorized path
                continue
        return None

    def check_file(self, virtual: str, *, fmt: str | None, since: float | None, artifacts: list[str],
                   contains: str | None = None) -> dict[str, Any]:
        """met: True = every requested aspect verified; False = verified NOT to hold; None = could not be checked."""
        result: dict[str, Any] = {"type": "file", "path": virtual, "met": False}
        resolved = self._resolve(virtual, artifacts)
        if resolved is None:
            # JARVIS can only create files inside authorized folders, and it knows every file this task wrote:
            # a deliverable it cannot resolve there was verifiably not produced by this task.
            result["evidence"] = ("no file of that name was written during this task" if "/" not in virtual.strip("/")
                                  else "not produced: outside the authorized folders")
            return result
        result["path"] = resolved.virtual
        path = resolved.path
        if not path.is_file():
            result["evidence"] = "file does not exist"
            return result
        size = path.stat().st_size
        if size == 0:
            result["evidence"] = "file is empty"
            return result
        # "Written during this task" comes from JARVIS's own effect log (which operations of this run wrote which
        # file), never from file timestamps or the model's wording. Checked before any parsing: only files this
        # run produced are opened by a parser.
        fresh = resolved.virtual in artifacts or resolved.virtual in self._written or str(path) in self._written
        if not fresh:
            result["evidence"] = "file exists but was not written during this task"
            return result
        fmt = (fmt or path.suffix.lstrip(".")).lower()
        from .files.validate import FORMATS, validate_guarded

        if fmt in FORMATS:
            check = validate_guarded(path, fmt, settings=getattr(self.hub, "settings", None))
            result["format"] = {"valid": check["valid"], "detail": check["detail"]}
            if check["valid"] is False:
                result["evidence"] = f"not a valid {fmt} file: {check['detail']}"
                return result
            if check["valid"] is None:
                result.update(met=None, evidence=f"{fmt} format could not be checked: {check['detail']}")
                return result
            form = check["detail"]
        else:
            result["format"] = {"valid": None, "detail": f"no format check for .{fmt}"}
            form = f".{fmt} file (format not checked)"
        result["content"] = "not checked (format checks do not judge content)"
        if contains:
            text = self._document_text(path, fmt)
            if not text or not text.strip():
                # e.g. a scanned PDF without a text layer: absence of the text is NOT shown, so it is not "unmet"
                result.update(met=None, content="text could not be read",
                              evidence=f"{form}; its text could not be read, so the expected text cannot be checked")
                return result
            if contains.lower() not in text.lower():
                result.update(content="expected text not found", evidence=f"{form}; expected text not found")
                return result
            result["content"] = "contains the expected text"
        result.update(met=True, evidence=f"{form}, {size} bytes, written during this task"
                      + ("; contains the expected text" if contains else ""))
        return result

    def _document_text(self, path: Any, fmt: str) -> str | None:
        """Text of a deliverable for content criteria. Office/PDF files go through the document extractor (in the
        isolated worker); 0.5.0 searched their raw - compressed - bytes, so file_contains could never be met for a
        real PDF or Word file. No OCR here: a scan without a text layer yields no text -> 'cannot be checked'."""
        from .files.extract import read_text

        try:
            if fmt in ("pdf", "docx", "xlsx", "pptx"):
                from .files.extract import extract_guarded

                extracted = extract_guarded(path, settings=self.hub.settings, ocr=None)
                return "\n".join(p.text for p in extracted.pages)
            return read_text(path, 2_000_000)[0]
        except Exception:  # noqa: BLE001 - unreadable: the content cannot be checked
            return None

    def check_criterion(self, c: dict[str, Any], *, since: float | None, artifacts: list[str]) -> dict[str, Any]:
        kind = c.get("type")
        if kind == "file_exists":
            out = self.check_file(c.get("path") or "", fmt=None, since=since, artifacts=artifacts)
        elif kind == "file_contains":
            out = self.check_file(c.get("path") or "", fmt=None, since=since, artifacts=artifacts,
                                  contains=c.get("text") or "")
        elif kind == "file_absent":
            resolved = self._resolve(c.get("path") or "", [])
            if resolved is None:
                out = {"path": c.get("path"), "met": None, "evidence": "cannot be checked: not in an authorized folder"}
            else:
                absent = not os.path.lexists(resolved.path)
                out = {"path": c.get("path"), "met": absent, "evidence": "absent" if absent else "still present"}
        elif kind == "folder_file_count":
            resolved = self._resolve(c.get("path") or "", [])
            pattern = (c.get("pattern") or "*").lower()
            minimum = int(c.get("min_count") or 1)
            if resolved is None:
                out = {"path": c.get("path"), "met": None, "evidence": "cannot be checked: not in an authorized folder"}
            else:
                count = 0
                if resolved.path.is_dir():
                    from fnmatch import fnmatch

                    count = sum(1 for p in resolved.path.iterdir() if p.is_file() and fnmatch(p.name.lower(), pattern))
                out = {"path": c.get("path"), "met": count >= minimum,
                       "evidence": f"{count} file(s) matching {pattern} (need at least {minimum})"}
        else:
            out = {"met": None, "evidence": "not machine-checkable"}
        out["type"] = kind
        out["source"] = "plan"
        return out

    # ------------------------------------------------------------------ verdict
    def assess(self, run: dict[str, Any], events: list[dict[str, Any]], state: Any, *, cancelled: bool,
               error_code: str | None, reply: str | None, grammar_calls: list[str] | None) -> tuple[str, dict[str, Any]]:
        artifacts: list[str] = list(getattr(state, "artifacts", None) or [])
        for e in events:
            if e.get("kind") == "artifact" and e.get("detail") and e["detail"] not in artifacts:
                artifacts.append(e["detail"])
        since = _parse_ts(run.get("created_at"))
        self._written = self._written_paths(run["id"])
        plan = json.loads(run["plan_json"]) if run.get("plan_json") else {}
        model_plan = plan.get("model_plan") or {}

        tools = [(e.get("tool"), e.get("status"), _detail(e)) for e in events
                 if e.get("kind") == "tool" and e.get("tool") != "update_plan"]
        ok_tools = [t for t, st, _ in tools if st == "ok"]
        # 0.5.1: operation-level matching, in chronological (event) order. A failure is settled only by a LATER
        # success of the same operation (same tool + same resources or normalized arguments), never by another
        # call that merely uses the same tool.
        calls = [{"seq": i, "tool": e.get("tool"), "status": e.get("status"), **_detail(e)}
                 for i, e in enumerate(events) if e.get("kind") == "tool" and e.get("tool") != "update_plan"]
        successes = [c for c in calls if c["status"] == "ok"]
        failures: list[dict[str, Any]] = []
        for call in calls:
            if call["status"] not in ("error", "denied"):
                continue
            code = call.get("error")
            if code in ENGINE_REFUSALS:
                continue
            if not any(ok["seq"] > call["seq"] and settles(call, ok) for ok in successes):
                failures.append({"tool": call["tool"], "error": code})
        # Proposals the owner rejected or let expire never appear as tool results: read them from the approvals;
        # their identity comes from the proposal's own timeline entry, their time from the decision.
        with self.hub.db.read() as conn:
            refused = conn.execute("SELECT id, tool, status, args_json FROM pending_actions WHERE run_id = ? AND"
                                   " status IN ('rejected', 'expired') ORDER BY created_at", (run["id"],)).fetchall()
        for row in refused:
            proposal = next((c for c in calls if c.get("approval") == row["id"]), None)
            anchor = next((i for i, e in enumerate(events) if e.get("kind") == "approval_decided"
                           and _detail(e).get("approval") == row["id"]), None)
            ident = dict(proposal) if proposal is not None else self._identity(row["tool"], row["args_json"])
            ident["tool"] = row["tool"]
            if anchor is None:
                anchor = proposal["seq"] if proposal is not None else len(events)
            if not any(ok["seq"] > anchor and settles(ident, ok) for ok in successes):
                failures.append({"tool": row["tool"], "error": "rejected_by_owner" if row["status"] == "rejected"
                                 else "approval_expired"})
        uncertain_ops = self._uncertain_operations(run["id"])

        checks: list[dict[str, Any]] = []
        for name in deliverables_from_request(run.get("goal") or ""):
            item = self.check_file(name, fmt=name.rsplit(".", 1)[-1], since=since, artifacts=artifacts)
            item["source"] = "request"
            checks.append(item)
        for d in model_plan.get("deliverables") or []:
            if any(c.get("path") == d.get("path") for c in checks):
                continue
            item = self.check_file(d.get("path") or "", fmt=d.get("format"), since=since, artifacts=artifacts)
            item["source"] = "plan"
            checks.append(item)
        for c in model_plan.get("acceptance") or []:
            checks.append(self.check_criterion(c, since=since, artifacts=artifacts))
        if grammar_calls:
            for item in grammar_calls:
                tool, args = (item, None) if isinstance(item, str) else (item[0], item[1])
                wanted = self._identity(tool, json.dumps(args)) if args is not None else None
                if wanted is None:  # no arguments known: the command's tool must have succeeded
                    met = tool in ok_tools
                else:
                    wanted["tool"] = tool
                    met = any(settles(wanted, ok) for ok in successes)
                checks.append({"type": "command", "tool": tool, "met": met, "source": "request",
                               "evidence": "succeeded" if met else "did not succeed"})
        steps = model_plan.get("steps") or []
        # Step statuses are the model's own report. Open steps count once the model tracks statuses at all (it
        # revised the plan or marked a step); a never-updated plan of 'pending' steps says nothing either way.
        tracked = int(model_plan.get("version") or 1) > 1 or any(s.get("status") != "pending" for s in steps)
        steps_open = [s.get("title") for s in steps
                      if s.get("status") == "failed" or (tracked and s.get("status") not in ("done", "skipped",
                                                                                            "failed"))]
        detail_steps = {"plan_steps": len(steps), "plan_tracked": tracked}

        unmet = [c for c in checks if c.get("met") is False]
        unverifiable = [c for c in checks if c.get("met") is None]
        met = [c for c in checks if c.get("met") is True]
        unfinished: list[str] = []
        unfinished += [f"{c.get('path') or c.get('tool')}: {c.get('evidence')}" for c in unmet]
        unfinished += [f"plan step not done: {title}" for title in steps_open]
        commands_failed = {c.get("tool") for c in unmet if c.get("type") == "command"}
        unfinished += [f"{f['tool']} failed ({f['error']})" for f in failures if f["tool"] not in commands_failed]
        mutating = self._mutating_ops(run["id"])
        detail: dict[str, Any] = {
            "checks": checks[:20], "unfinished": unfinished[:20], "failures": failures[:20],
            "uncertain": sorted({u["tool"] for u in uncertain_ops})[:10],
            "unverified": [f"{c.get('path') or c.get('type')}: {c.get('evidence')}" for c in unverifiable][:20],
            "actions_ok": len(ok_tools), "changes_made": mutating, "error_code": error_code, **detail_steps,
        }

        if cancelled:
            detail["reason"] = "cancelled"
            return "CANCELLED", detail
        if uncertain_ops:
            detail["reason"] = "an action's real effect is uncertain"
            return "UNKNOWN_OUTCOME", detail
        blockers = [f for f in failures if _blocking(f["error"])] + ([{"error": error_code}] if _blocking(error_code) else [])
        if blockers:
            detail["reason"] = "needs the owner: " + ", ".join(sorted({b["error"] for b in blockers if b["error"]}))
            return "BLOCKED", detail
        progress = bool(ok_tools) or bool(met)
        if unfinished or error_code:
            if error_code and not unfinished:
                unfinished.append(f"the task stopped early ({error_code})")
                detail["unfinished"] = unfinished[:20]
            detail["reason"] = "requirements unmet" if unmet else ("unresolved failure" if failures else
                                                                   "the task did not finish")
            return ("PARTIALLY_COMPLETED" if progress else "FAILED"), detail
        if unverifiable:
            # 0.5.1: a criterion that cannot be checked is never counted as met because others passed
            detail["reason"] = (f"{len(unverifiable)} requirement(s) could not be checked automatically"
                                + (f"; the other {len(met)} were checked and met" if met else ""))
            detail["unfinished"] = ["check yourself: " + u for u in detail["unverified"]][:20]
            return "UNKNOWN_OUTCOME", detail
        if checks:
            detail["reason"] = "every requirement was checked and met"
            detail["basis"] = "requirements checked"
            return "COMPLETED", detail
        if mutating:
            weak = [t for t, st, d in tools if st == "ok" and self._changes(t) and not (d.get("verified") is True
                                                                                       or self.strong(t))]
            if weak:
                detail["reason"] = "the effect of " + ", ".join(sorted(set(weak))) + " cannot be verified automatically"
                detail["unfinished"] = ["check the result yourself"]
                return "UNKNOWN_OUTCOME", detail
            if multi_step(run.get("goal") or "") and not model_plan.get("steps"):
                detail["reason"] = ("several steps were requested but no plan or checkable requirement was recorded, "
                                    "so it cannot be shown that every step was done")
                detail["unfinished"] = ["check that every requested step was done"]
                return "UNKNOWN_OUTCOME", detail
            detail["reason"] = "every change was verified by the tool that made it"
            detail["basis"] = ("verified actions" + (" + plan (steps self-reported by the model)"
                                                     if model_plan.get("steps") else ""))
            detail["note"] = "no explicit acceptance criteria were given"
            return "COMPLETED", detail
        if (reply or "").strip():
            detail["reason"] = "information request answered; no changes were needed"
            detail["basis"] = "answer"
            return "COMPLETED", detail
        detail["reason"] = "no answer and no result"
        return "FAILED", detail

    def _written_paths(self, run_id: str) -> set[str]:
        out: set[str] = set()
        with self.hub.db.read() as conn:
            rows = conn.execute("SELECT e.intent_json FROM effect_log e JOIN operations o ON o.op_id = e.op_id"
                                " WHERE o.run_id = ? AND e.status IN ('done', 'reconciled_done')", (run_id,)).fetchall()
        for row in rows:
            try:
                intent = json.loads(row["intent_json"])
            except (TypeError, ValueError):
                continue
            for key in ("virtual", "path", "dst"):
                if intent.get(key):
                    out.add(str(intent[key]))
        return out

    def _changes(self, tool: str | None) -> bool:
        spec = self.hub.extras.get("registry").get(tool) if (tool and self.hub.extras.get("registry")) else None
        return bool(spec is not None and spec.mutating)

    def _uncertain_operations(self, run_id: str) -> list[dict[str, Any]]:
        """Operations of this run whose effect is still uncertain (0.5.1). Settled only by (a) explicit
        reconciliation - the real state is checked again now - or (b) the owner's fresh approval of an operation on
        the same resources, executed AFTER the uncertainty arose (recorded as resolved_by when it completes). An
        earlier success - or a later success of the same tool on something else - settles nothing."""
        journal = getattr(self.hub, "journal", None)
        if journal is None:
            return []
        out = []
        workers = getattr(self.hub, "workers", None)
        running = workers.running_ops() if workers is not None else set()
        for row in journal.open_uncertain():
            if row["run_id"] != run_id:
                continue
            spec = self.hub.extras.get("registry").get(row["tool"]) if self.hub.extras.get("registry") else None
            if journal.rereconcile(row, bool(spec is not None and spec.transactional), running):
                continue
            out.append(row)
        return out

    def _identity(self, tool: str, args_json: str | None) -> dict[str, Any]:
        from .opident import identify

        try:
            arguments = json.loads(args_json) if args_json else {}
        except (TypeError, ValueError):
            arguments = {}
        registry = self.hub.extras.get("registry")
        ident = identify(tool, arguments, spec=registry.get(tool) if registry else None,
                         guard=getattr(self.hub, "guard", None))
        return {"tool": tool, **ident.event_detail()}

    def _mutating_ops(self, run_id: str) -> int:
        with self.hub.db.read() as conn:
            row = conn.execute("SELECT COUNT(*) FROM operations WHERE run_id = ? AND mutating = 1 AND"
                               " (status = 'succeeded' OR outcome IN ('done', 'partial'))", (run_id,)).fetchone()
            approved = conn.execute("SELECT COUNT(*) FROM pending_actions WHERE run_id = ? AND status = 'approved'"
                                    " AND action_status = 'ok'", (run_id,)).fetchone()
        return int(row[0]) + int(approved[0])


def _detail(event: dict[str, Any]) -> dict[str, Any]:
    raw = event.get("detail")
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}
