"""ServiceHub (0.3): the subsystems that tools and API endpoints share.

Built once per app. Optional capabilities (OCR, desktop backend, browser, sandbox) report their availability
honestly instead of failing at import time.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from .config import PROJECT_ROOT, Settings
from .db import Database
from .files.index import FileIndex
from .files.manage import FileManager
from .files.ocr import get_ocr
from .permissions.cancel import StopController
from .permissions.paths import FolderError, FolderStore, PathGuard
from .permissions.scopes import ScopeStore, ToolPermissionStore
from .runs import RunStore
from .util import Clock

log = logging.getLogger("jarvis.hub")

MANAGED = (("uploads", "uploads"), ("jarvis-output", "output"))


@dataclass
class ServiceHub:
    settings: Settings
    db: Database
    clock: Clock
    folders: FolderStore
    guard: PathGuard
    scopes: ScopeStore
    stop: StopController
    runs: RunStore
    index: FileIndex
    files: FileManager
    ocr: Any = None
    providers: Any = None
    budget: Any = None
    usage: Any = None
    audit: Any = None
    desktop: Any = None
    vision: Any = None
    web: Any = None
    browser: Any = None
    sandbox: Any = None
    git: Any = None
    extras: dict[str, Any] = field(default_factory=dict)
    tool_modes: ToolPermissionStore | None = None
    journal: Any = None   # 0.5: execution.OperationJournal (operations + side-effect write-ahead log)
    workers: Any = None   # 0.5: execution.WorkerRegistry (running tool executions, two-phase cancel)
    integrations: Any = None  # 0.7.0: integrations.manager.IntegrationManager (None when the feature is off)
    external: Any = None      # 0.7.0: MCP servers and plugins (extensions.ExternalTools)
    workflows: Any = None     # 0.7.0: workflow engine
    _isolated: Any = None

    @property
    def isolated(self) -> Any:
        """Child process for work that must be hard-cancellable (document parsing); started on first use."""
        if self._isolated is None:
            from .execution import shared_runner

            self._isolated = shared_runner(self.settings.isolated_memory_mb, self.settings.isolated_idle_s)
        return self._isolated

    def recover_operations(self, transactional: Any) -> list[dict[str, Any]]:
        """Startup (0.5): reconcile operations a crash interrupted; record the outcome on interrupted approvals.
        Nothing is executed again."""
        recovered = self.journal.recover(transactional)
        for item in recovered:
            approval_id = item.get("approval_id")
            if approval_id:
                code = {"done": None, "not_done": "not_executed_interrupted",
                        "partial": "interrupted_partially_done"}.get(item["outcome"], "interrupted_unknown_outcome")
                status = "ok" if item["outcome"] == "done" else "error"
                result = None
                if status == "ok":
                    result = '{"reconciled": true, "note": "finished before the interruption; verified on disk"}'
                with self.db.transaction() as conn:
                    conn.execute("UPDATE pending_actions SET action_status = ?, error_code = ?, result_json ="
                                 " COALESCE(result_json, ?) WHERE id = ? AND action_status IS NULL",
                                 (status, code, result, approval_id))
            if item.get("run_id"):
                self.runs.event(item["run_id"], "operation_recovered", tool=item["tool"], status=item["outcome"],
                                detail={"op_id": item["op_id"]})
        if recovered:
            log.warning("recovered %d interrupted operation(s): %s", len(recovered),
                        ", ".join(f"{r['tool']}={r['outcome']}" for r in recovered[:10]))
        return recovered

    def confirm_if_stopping(self, run_id: str) -> None:
        if self.runs.state(run_id) == "stopping" and self.workers.idle(run_id):
            self.runs.confirm_cancel(run_id, detail={"workers": 0})

    def capabilities(self) -> dict[str, Any]:
        from .files.ocr import ocr_status

        return {
            "ocr": ocr_status(self.settings),
            "desktop": self.desktop.status() if self.desktop is not None else {"available": False},
            "browser": self.browser.status() if self.browser is not None else {"available": False},
            "search": self.web.status() if self.web is not None else {"available": False},
            "sandbox": self.sandbox.status() if self.sandbox is not None else {"available": False},
            "vision": self.vision.status() if self.vision is not None else {"available": False},
            "knowledge": self._knowledge_status(),
        }

    def _knowledge_status(self) -> dict[str, Any]:
        from .files.embeddings import status as embedding_status

        watcher = self.extras.get("watcher")
        return {"embeddings": embedding_status(self.settings, self.index.dense),
                "watcher": watcher.status() if watcher is not None else None,
                "search": "hybrid (names, BM25, local vectors" + (", multilingual embeddings" if self.index.dense
                                                                 else "") + ", reciprocal rank fusion)"}


def build_hub(settings: Settings, db: Database, clock: Clock, *, providers: Any = None, budget: Any = None,
              usage: Any = None, audit: Any = None, desktop_backend: Any = None, browser_factory: Any = None,
              search_transport: Any = None, capture_backend: Any = None) -> ServiceHub:
    data_dir = settings.resolved_data_dir
    protected = [data_dir, PROJECT_ROOT / ".env"]
    folders = FolderStore(db, clock, protected)
    guard = PathGuard(folders)
    ocr = get_ocr(settings)
    hub = ServiceHub(
        settings=settings, db=db, clock=clock, folders=folders, guard=guard, scopes=ScopeStore(db, clock),
        stop=StopController(), runs=RunStore(db, clock),
        index=FileIndex(db, settings, clock, folders, guard, ocr=ocr),
        files=FileManager(db, clock, guard, settings.data_path("backups")),
        ocr=ocr, providers=providers, budget=budget, usage=usage, audit=audit,
    )
    hub.tool_modes = ToolPermissionStore(db, clock)
    # 0.6: the egress gate (private mode) - before anything that can send data out is built
    from .privacy import EgressGuard

    hub.privacy = EgressGuard(audit, allowed_hosts=tuple(
        h.strip().lower() for h in str(settings.private_allowed_hosts or "").split(",") if h.strip()))
    if providers is not None:
        providers.privacy = hub.privacy
    from .execution import OperationJournal, WorkerRegistry

    hub.journal = OperationJournal(db, clock)
    hub.workers = WorkerRegistry()
    hub.workers.on_idle = hub.confirm_if_stopping
    _ensure_managed_folders(hub)
    hub.runs.fail_stale()
    from .files.embeddings import build_dense
    from .files.watcher import FolderWatcher

    hub.index.dense = build_dense(settings)
    hub.extras["watcher"] = FolderWatcher(hub, interval_s=settings.watch_interval_s,
                                          pass_budget_s=settings.watch_pass_budget_s)

    from .desktop.engine import ComputerControl
    from .desktop.system import SystemMonitor

    hub.desktop = ComputerControl(settings if settings.feature_desktop else settings.model_copy(
        update={"desktop_backend": "off"}), hub, backend=desktop_backend if settings.feature_desktop else None)
    hub.extras["system"] = SystemMonitor()
    from .vision.screen import ScreenVision

    hub.vision = ScreenVision(settings, hub, capture_backend=capture_backend)
    from .vision.watch import ScreenWatch

    hub.vision.watch = ScreenWatch(hub.vision, hub)
    from .web.research import WebResearch

    hub.web = WebResearch(settings, hub, transport=search_transport)
    from .web.browser import BrowserController

    hub.browser = BrowserController(settings, hub, factory=browser_factory)
    from .dev.sandbox import Sandbox

    hub.sandbox = Sandbox(settings, hub)
    hub.extras["disabled_tools"] = disabled_tools(settings)
    # 0.6: hardware awareness and the resource manager (the mode manager is attached in create_app)
    from .hardware import HardwareDetector, ollama_probe
    from .resources import ResourceManager, ollama_unloader

    hub.hardware = HardwareDetector(settings, ollama_probe=ollama_probe(settings))
    hub.resources = ResourceManager(hub, hub.hardware, queue_wait_s=settings.queue_wait_s)
    hub.resources.unloaders["ollama"] = ollama_unloader(settings)
    if hub.index.dense is not None and hasattr(hub.index.dense, "unload_if_idle"):
        hub.resources.idle_checks["embedding model"] = hub.index.dense.unload_if_idle
    # 0.7.0: connected services (secrets in the OS credential store; never a plain file)
    hub.integrations = None
    if settings.feature_integrations:
        _build_integrations(hub, settings, db, audit)
    hub.stop.add_hook("desktop", hub.desktop.emergency_release)
    hub.stop.add_hook("browser", hub.browser.emergency_close)
    hub.stop.add_hook("sandbox", hub.sandbox.kill_all)
    # 0.7.0: MCP servers and plugins (nothing runs until the owner adds, reviews and switches one on)
    if settings.feature_external_tools:
        _build_external(hub, settings, db, audit)
        hub.stop.add_hook("external", hub.external.emergency_stop)
    return hub


# 0.5: optional features and the tools that belong to them. A feature that is off is not offered to the model,
# refused if proposed anyway, and its libraries are never loaded.
FEATURE_TOOLS: dict[str, frozenset[str]] = {
    "feature_desktop": frozenset({"copy_to_clipboard", "focus_window", "invoke_control", "launch_app", "list_apps",
                                  "list_dialogs", "list_windows", "mouse_click", "open_menu", "open_path", "press_keys",
                                  "read_clipboard", "read_menu", "reveal_in_explorer", "set_control_text",
                                  "set_volume", "type_text", "window_elements", "window_state"}),
    "feature_browser": frozenset({"browser_click", "browser_fill", "browser_open", "browser_read", "browser_submit"}),
    "feature_web": frozenset({"create_research_report", "download_file", "fetch_page", "research_topic",
                              "web_search"}),
    "feature_screen": frozenset({"analyze_screenshot", "capture_screen", "compare_screenshots", "list_monitors",
                                 "locate_on_screen"}),
    "feature_integrations": frozenset({"list_integrations", "integration_read", "integration_write"}),
    "feature_external_tools": frozenset({"list_external_tools", "external_tool"}),
    "feature_workflows": frozenset({"list_workflows", "workflow_status", "create_workflow", "start_workflow",
                                    "cancel_workflow_run"}),
}


def _build_integrations(hub: ServiceHub, settings: Settings, db: Database, audit: Any) -> None:
    from .integrations.credentials import CredentialStore, choose_backend
    from .integrations.manager import IntegrationManager
    from .integrations.services import builtin_connectors
    from .settings_store import SettingsStore

    try:
        backend = choose_backend(settings.credential_store)
    except Exception as exc:  # noqa: BLE001 - e.g. "keyring" requested but not installed
        from .integrations.credentials import MemoryBackend

        log.warning("credential store %s unavailable (%s); secrets are kept in memory only",
                    settings.credential_store, type(exc).__name__)
        backend = MemoryBackend()
    manager = IntegrationManager(settings, SettingsStore(db, hub.clock), CredentialStore(backend),
                                 guard=hub.privacy, audit=audit, db=db)
    for connector in builtin_connectors():
        manager.register(connector)
    resources = getattr(hub, "resources", None)
    if resources is not None:
        manager.slots.set_capacity(resources.parallel_capacity())
        resources.listeners.append(lambda: manager.slots.set_capacity(resources.parallel_capacity()))
    hub.integrations = manager


def _build_external(hub: ServiceHub, settings: Settings, db: Database, audit: Any) -> None:
    from .extensions.manager import ExternalTools
    from .integrations.credentials import CredentialStore, MemoryBackend
    from .integrations.http import HttpClient
    from .settings_store import SettingsStore

    credentials = hub.integrations.credentials if hub.integrations is not None else CredentialStore(MemoryBackend())

    def http_client(sid: str, url: str) -> HttpClient:
        import urllib.parse

        host = urllib.parse.urlsplit(url).hostname or ""
        return HttpClient(f"mcp-{sid}", allowed_hosts=(host,), guard=hub.privacy, timeout_s=60,
                          egress_kind="external_processes", max_retries=0)

    resources = getattr(hub, "resources", None)
    manager = ExternalTools(SettingsStore(db, hub.clock), credentials, guard=hub.privacy,
                            data_dir=settings.resolved_data_dir, audit=audit, http_client_factory=http_client,
                            capacity=(resources.parallel_capacity if resources is not None else None))
    if resources is not None:
        resources.idle_checks["mcp_servers"] = manager.stop_idle
    hub.extras.setdefault("mode_listeners", []).append(manager.on_mode)
    hub.external = manager


def disabled_tools(settings: Settings) -> frozenset[str]:
    names: set[str] = set()
    for flag, tools in FEATURE_TOOLS.items():
        if not getattr(settings, flag, True):
            names |= tools
    return frozenset(names)


def _ensure_managed_folders(hub: ServiceHub) -> None:
    existing = {f.label for f in hub.folders.list()}
    for label, sub in MANAGED:
        if label in existing:
            continue
        path = hub.settings.data_path(sub)
        try:
            hub.folders.add(path=str(path), label=label, access="readwrite", external_ai=False, managed=True)
        except FolderError as exc:  # e.g. the data dir lies inside a system folder
            log.warning("managed folder %s not available: %s", label, exc.code)
