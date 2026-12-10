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
    _ensure_managed_folders(hub)
    hub.runs.fail_stale()
    from .files.embeddings import build_dense
    from .files.watcher import FolderWatcher

    hub.index.dense = build_dense(settings)
    hub.extras["watcher"] = FolderWatcher(hub, interval_s=settings.watch_interval_s,
                                          pass_budget_s=settings.watch_pass_budget_s)

    from .desktop.engine import ComputerControl
    from .desktop.system import SystemMonitor

    hub.desktop = ComputerControl(settings, hub, backend=desktop_backend)
    hub.extras["system"] = SystemMonitor()
    from .vision.screen import ScreenVision

    hub.vision = ScreenVision(settings, hub, capture_backend=capture_backend)
    from .web.research import WebResearch

    hub.web = WebResearch(settings, hub, transport=search_transport)
    from .web.browser import BrowserController

    hub.browser = BrowserController(settings, hub, factory=browser_factory)
    from .dev.sandbox import Sandbox

    hub.sandbox = Sandbox(settings, hub)
    hub.stop.add_hook("desktop", hub.desktop.emergency_release)
    hub.stop.add_hook("browser", hub.browser.emergency_close)
    hub.stop.add_hook("sandbox", hub.sandbox.kill_all)
    return hub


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
