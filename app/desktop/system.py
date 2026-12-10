"""System resource monitoring with psutil (cross-platform; verified on Linux, untested on Windows)."""

from __future__ import annotations

import os
import time
from typing import Any

import psutil


class SystemMonitor:
    def snapshot(self, *, top: int = 8) -> dict[str, Any]:
        cpu = psutil.cpu_percent(interval=0.2)
        memory = psutil.virtual_memory()
        disks = []
        for part in psutil.disk_partitions(all=False):
            if part.fstype in ("", "squashfs", "tmpfs", "overlay") or "loop" in part.device:
                continue
            try:
                usage = psutil.disk_usage(part.mountpoint)
            except (PermissionError, OSError):
                continue
            disks.append({"mount": part.mountpoint, "total_gb": round(usage.total / 1e9, 1),
                          "used_percent": usage.percent})
        procs = []
        for proc in psutil.process_iter(["name", "memory_info", "cpu_percent", "status"]):
            try:
                info = proc.info
                procs.append({"name": info["name"], "pid": proc.pid,
                              "memory_mb": round((info["memory_info"].rss if info["memory_info"] else 0) / 1e6, 1),
                              "status": info["status"]})
            except (psutil.Error, OSError):
                continue
        procs.sort(key=lambda p: p["memory_mb"], reverse=True)
        battery = None
        try:
            bat = psutil.sensors_battery()
            if bat is not None:
                battery = {"percent": round(bat.percent), "plugged_in": bat.power_plugged}
        except (AttributeError, NotImplementedError, OSError):
            battery = None
        me = psutil.Process(os.getpid())
        return {
            "cpu_percent": cpu, "cpu_count": psutil.cpu_count(logical=True),
            "memory": {"total_gb": round(memory.total / 1e9, 1), "used_percent": memory.percent,
                       "available_gb": round(memory.available / 1e9, 1)},
            "disks": disks[:8], "top_processes": procs[:top],
            "zombie_or_stopped": [p["name"] for p in procs if p["status"] in ("zombie", "stopped")][:10],
            "battery": battery, "uptime_hours": round((time.time() - psutil.boot_time()) / 3600, 1),
            "jarvis_memory_mb": round(me.memory_info().rss / 1e6, 1),
        }

    def running_apps(self) -> list[dict[str, Any]]:
        names: dict[str, int] = {}
        for proc in psutil.process_iter(["name"]):
            try:
                name = proc.info["name"] or "?"
            except (psutil.Error, OSError):
                continue
            names[name] = names.get(name, 0) + 1
        return [{"name": n, "processes": c} for n, c in sorted(names.items(), key=lambda kv: kv[0].lower())][:300]
