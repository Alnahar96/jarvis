"""Windows application discovery (0.7.0): Start Menu shortcuts, "App Paths" registry entries, Store apps.

Discovery only SUGGESTS applications. Nothing is launched and nothing is added to the allowlist: the owner adds a
suggestion with one click in the dashboard (an agent cannot). Terminals, shells, credential and security tools
are never suggested.

The .lnk reader follows the published Shell Link format (MS-SHLLINK): header, optional LinkTargetIDList,
LinkInfo (LocalBasePath / CommonPathSuffix) and, as a fallback, the environment-variable data block. It needs no
pywin32. Store (UWP/MSIX) apps come from PowerShell `Get-StartApps` and are started through
`explorer.exe shell:AppsFolder\\<AppUserModelID>`.

Verification: parsing is tested with shortcut files built to the specification, registry and PowerShell with
recorded answers. Not yet run against a real Windows Start Menu.
"""

from __future__ import annotations

import json
import ntpath
import os
import re
import struct
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .engine import PROTECTED_PROCESSES

LNK_CLSID = bytes.fromhex("0114020000000000c000000000000046")
NEVER_SUGGEST = {"cmd.exe", "powershell.exe", "pwsh.exe", "wt.exe", "windowsterminal.exe", "regedit.exe",
                 "mmc.exe", "taskmgr.exe", "msconfig.exe", "credwiz.exe", "control.exe", "mstsc.exe",
                 "wscript.exe", "cscript.exe", "mshta.exe", "rundll32.exe", "uninstall.exe", "unins000.exe",
                 "bash.exe", "wsl.exe", "keepass.exe", "1password.exe", "bitwarden.exe"}
NEVER_SUGGEST_NAMES = re.compile(r"uninstall|deinstall|readme|help|documentation|license|website|support",
                                 re.IGNORECASE)


def read_lnk(data: bytes) -> dict[str, Any] | None:
    """Target path, arguments and working directory of a Windows shortcut, or None if it is not one."""
    if len(data) < 76 or struct.unpack_from("<I", data, 0)[0] != 0x4C or data[4:20] != LNK_CLSID:
        return None
    flags = struct.unpack_from("<I", data, 20)[0]
    unicode = bool(flags & 0x80)
    pos = 76
    try:
        if flags & 0x01:  # HasLinkTargetIDList
            pos += 2 + struct.unpack_from("<H", data, pos)[0]
        target = None
        if flags & 0x02:  # HasLinkInfo
            info_size, header_size, info_flags, _vol, base_off, _net, suffix_off = struct.unpack_from(
                "<IIIIIII", data, pos)
            if info_flags & 0x01:
                base = _cstr(data, pos + base_off)
                suffix = _cstr(data, pos + suffix_off)
                if header_size >= 0x24:  # unicode variants
                    ubase_off, usuffix_off = struct.unpack_from("<II", data, pos + 28)
                    base = _wstr(data, pos + ubase_off) or base
                    suffix = _wstr(data, pos + usuffix_off) or suffix
                target = base + suffix if suffix else base
            pos += info_size
        strings: dict[str, str] = {}
        for bit, key in ((0x04, "name"), (0x08, "relative_path"), (0x10, "working_dir"), (0x20, "arguments"),
                         (0x40, "icon")):
            if flags & bit:
                count = struct.unpack_from("<H", data, pos)[0]
                pos += 2
                if unicode:
                    strings[key] = data[pos:pos + count * 2].decode("utf-16-le", errors="replace")
                    pos += count * 2
                else:
                    strings[key] = data[pos:pos + count].decode("mbcs" if os.name == "nt" else "latin-1",
                                                                errors="replace")
                    pos += count
        if not target:  # EnvironmentVariableDataBlock (e.g. %ProgramFiles%\\...)
            while pos + 8 <= len(data):
                size, sig = struct.unpack_from("<II", data, pos)
                if size < 8:
                    break
                if sig == 0xA0000001 and size >= 788:
                    target = _wstr(data, pos + 268) or _cstr(data, pos + 8)
                    break
                pos += size
    except (struct.error, IndexError):
        return None
    if not target:
        return None
    return {"target": target, "arguments": strings.get("arguments", ""), "working_dir": strings.get("working_dir"),
            "description": strings.get("name")}


def _cstr(data: bytes, pos: int) -> str:
    end = data.index(b"\x00", pos)
    return data[pos:end].decode("latin-1")


def _wstr(data: bytes, pos: int) -> str:
    end = pos
    while end + 1 < len(data) and data[end:end + 2] != b"\x00\x00":
        end += 2
    return data[pos:end].decode("utf-16-le", errors="replace")


def _expand(path: str) -> str:
    return os.path.expandvars(path)


def suggestable(exe: str, name: str) -> bool:
    base = ntpath.basename(exe).lower()  # Windows paths (also when tested elsewhere)
    return (base.endswith(".exe") and base not in NEVER_SUGGEST and base not in PROTECTED_PROCESSES
            and not NEVER_SUGGEST_NAMES.search(name))


def start_menu_dirs(env: dict[str, str] | None = None) -> list[Path]:
    env = env if env is not None else dict(os.environ)
    dirs = []
    for var, sub in (("PROGRAMDATA", r"Microsoft\Windows\Start Menu\Programs"),
                     ("APPDATA", r"Microsoft\Windows\Start Menu\Programs")):
        if env.get(var):
            dirs.append(Path(env[var]) / Path(sub.replace("\\", os.sep)))
    return dirs


def scan_start_menu(dirs: list[Path], *, exists: Callable[[str], bool] = os.path.isfile,
                    limit: int = 2000) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    count = 0
    for root in dirs:
        if not root.is_dir():
            continue
        for lnk in sorted(root.rglob("*.lnk")):
            count += 1
            if count > limit:
                break
            try:
                info = read_lnk(lnk.read_bytes()[:256 * 1024])
            except OSError:
                continue
            if info is None:
                continue
            exe = _expand(info["target"])
            name = lnk.stem
            if not suggestable(exe, name) or not exists(exe):
                continue
            key = exe.lower()
            if key not in found:
                found[key] = {"name": name, "path": exe, "process": ntpath.basename(exe), "source": "start_menu",
                              "arguments": info["arguments"][:200] or None}
    return list(found.values())


def scan_app_paths(winreg: Any, *, exists: Callable[[str], bool] = os.path.isfile) -> list[dict[str, Any]]:
    """HKLM/HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\App Paths\\<name>.exe -> (default) value."""
    if winreg is None:
        return []
    out: dict[str, dict[str, Any]] = {}
    key_path = r"Software\Microsoft\Windows\CurrentVersion\App Paths"
    for hive in (getattr(winreg, "HKEY_CURRENT_USER", None), getattr(winreg, "HKEY_LOCAL_MACHINE", None)):
        if hive is None:
            continue
        try:
            root = winreg.OpenKey(hive, key_path)
        except OSError:
            continue
        index = 0
        while index < 2000:
            try:
                sub = winreg.EnumKey(root, index)
            except OSError:
                break
            index += 1
            try:
                key = winreg.OpenKey(root, sub)
                try:
                    value, _ = winreg.QueryValueEx(key, "")
                finally:
                    close = getattr(winreg, "CloseKey", None)
                    if close is not None:
                        close(key)
            except OSError:
                continue
            exe = _expand(str(value).strip().strip('"'))
            name = ntpath.splitext(sub)[0]
            if suggestable(exe, name) and exists(exe) and exe.lower() not in out:
                out[exe.lower()] = {"name": name, "path": exe, "process": ntpath.basename(exe), "source": "app_paths"}
    return list(out.values())


def scan_store_apps(run_powershell: Callable[[str], Any] | None) -> list[dict[str, Any]]:
    """Get-StartApps -> [{Name, AppID}]; only packaged apps (AppID with '!')."""
    if run_powershell is None:
        return []
    try:
        data = run_powershell("Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress")
    except Exception:  # noqa: BLE001 - PowerShell missing or blocked
        return []
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return []
    items = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
    out = []
    for item in items[:1000]:
        name, aumid = str(item.get("Name", ""))[:100], str(item.get("AppID", ""))[:300]
        if "!" not in aumid or not re.fullmatch(r"[A-Za-z0-9._\-]+_[a-z0-9]{13}![A-Za-z0-9._\-]+", aumid):
            continue
        if NEVER_SUGGEST_NAMES.search(name) or re.search(r"terminal|powershell|settings|security", aumid, re.I):
            continue
        out.append({"name": name, "aumid": aumid, "process": None, "source": "store"})
    return out


def discover(*, env: dict[str, str] | None = None, winreg: Any = None,
             run_powershell: Callable[[str], Any] | None = None,
             exists: Callable[[str], bool] = os.path.isfile) -> list[dict[str, Any]]:
    apps = scan_start_menu(start_menu_dirs(env), exists=exists) + scan_app_paths(winreg, exists=exists)
    seen = {a["path"].lower() for a in apps if a.get("path")}
    unique = []
    for app in apps:
        key = app["path"].lower()
        if key in seen:
            seen.discard(key)
            unique.append(app)
    unique += scan_store_apps(run_powershell)
    for app in unique:
        app["suggested_id"] = re.sub(r"[^a-z0-9]+", "_", app["name"].lower()).strip("_")[:40] or "app"
    return sorted(unique, key=lambda a: a["name"].lower())
