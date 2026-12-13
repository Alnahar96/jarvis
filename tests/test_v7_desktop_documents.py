"""0.7.0: Windows app discovery, closing windows, multi-step desktop sequences, document editing with previews.

The desktop runs on the simulated backend (MockDesktop). The .lnk reader is tested with shortcut files built to
the Shell Link specification; registry and PowerShell answers are recorded. Real Windows runs: not yet.
"""

from __future__ import annotations

import io
import struct
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from app.desktop import discovery
from app.policy import Decision, TurnContext, evaluate
from app.tool_errors import ToolError
from app.tools import build_default_registry
from app.tools.registry import ToolContext
from tests.v3helpers import V3, Script, call, text

REG = build_default_registry()


# ---------------------------------------------------------------------------------------------- .lnk builder
def make_lnk(target: str, *, args: str = "", workdir: str = "", env_only: bool = False) -> bytes:
    """A minimal shortcut per MS-SHLLINK: header + LinkInfo (LocalBasePath) + unicode string data."""
    flags = 0x80  # IsUnicode
    body = b""
    if not env_only:
        flags |= 0x02  # HasLinkInfo
        base = target.encode("latin-1") + b"\x00"
        header_size = 0x1C
        info = struct.pack("<IIIIIII", 0, header_size, 0x01, 0, header_size, 0, header_size + len(base)) + base + b"\x00"
        info = struct.pack("<I", len(info)) + info[4:]
        body += info
    if workdir:
        flags |= 0x10
        body += struct.pack("<H", len(workdir)) + workdir.encode("utf-16-le")
    if args:
        flags |= 0x20
        body += struct.pack("<H", len(args)) + args.encode("utf-16-le")
    if env_only:
        flags |= 0x200  # HasExpString
        ansi = target.encode("latin-1").ljust(260, b"\x00")
        wide = target.encode("utf-16-le").ljust(520, b"\x00")
        body += struct.pack("<II", 788, 0xA0000001) + ansi + wide
    body += struct.pack("<I", 0)  # terminal block
    header = struct.pack("<I", 0x4C) + discovery.LNK_CLSID + struct.pack("<I", flags) + b"\x00" * (76 - 24)
    return header + body


class FakeReg:
    """winreg stand-in: {hive: {subkey name: (default) value}} under ...\\App Paths."""
    HKEY_CURRENT_USER = "HKCU"
    HKEY_LOCAL_MACHINE = "HKLM"

    def __init__(self, entries: dict[str, dict[str, str]]) -> None:
        self.entries = entries

    def OpenKey(self, parent: Any, path: str) -> Any:  # noqa: N802 - winreg API
        if isinstance(parent, tuple):
            return (parent[0], path)
        if parent not in self.entries:
            raise OSError("no key")
        return (parent, None)

    def EnumKey(self, key: Any, index: int) -> str:  # noqa: N802
        names = sorted(self.entries[key[0]])
        if index >= len(names):
            raise OSError("no more")
        return names[index]

    def QueryValueEx(self, key: Any, name: str) -> tuple[str, int]:  # noqa: N802
        return self.entries[key[0]][key[1]], 1


def test_lnk_reader_follows_the_shell_link_format() -> None:
    info = discovery.read_lnk(make_lnk(r"C:\Program Files\Mozilla Firefox\firefox.exe", args="-private",
                                       workdir=r"C:\Program Files\Mozilla Firefox"))
    assert info == {"target": r"C:\Program Files\Mozilla Firefox\firefox.exe", "arguments": "-private",
                    "working_dir": r"C:\Program Files\Mozilla Firefox", "description": None}
    env = discovery.read_lnk(make_lnk(r"%ProgramFiles%\App\app.exe", env_only=True))
    assert env is not None and env["target"] == r"%ProgramFiles%\App\app.exe"
    assert discovery.read_lnk(b"not a shortcut") is None
    assert discovery.read_lnk(make_lnk("x")[:80]) is None  # truncated: no crash


def test_start_menu_app_paths_and_store_apps_are_suggested_safely(tmp_path: Path) -> None:
    menu = tmp_path / "ProgramData" / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    (menu / "Tools").mkdir(parents=True)
    (menu / "Firefox.lnk").write_bytes(make_lnk(r"C:\Apps\firefox.exe"))
    (menu / "Tools" / "Command Prompt.lnk").write_bytes(make_lnk(r"C:\Windows\System32\cmd.exe"))
    (menu / "Tools" / "Uninstall Foo.lnk").write_bytes(make_lnk(r"C:\Apps\foo\unins000.exe"))
    (menu / "Gone.lnk").write_bytes(make_lnk(r"C:\Apps\gone.exe"))
    exists = {r"C:\Apps\firefox.exe", r"C:\Windows\System32\cmd.exe", r"C:\Apps\foo\unins000.exe",
              r"C:\Apps\GIMP\gimp.exe", r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"}.__contains__
    reg = FakeReg({"HKLM": {"gimp.exe": r'"C:\Apps\GIMP\gimp.exe"',
                            "powershell.exe": r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"}})
    store_json = ('[{"Name":"Calculator","AppID":"Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"},'
                  '{"Name":"Terminal","AppID":"Microsoft.WindowsTerminal_8wekyb3d8bbwe!App"},'
                  '{"Name":"Firefox","AppID":"C:\\\\Apps\\\\firefox.exe"}]')
    found = discovery.discover(env={"PROGRAMDATA": str(tmp_path / "ProgramData")}, winreg=reg,
                               run_powershell=lambda cmd: store_json, exists=exists)
    names = {(a["name"], a["source"]) for a in found}
    assert ("Firefox", "start_menu") in names and ("gimp", "app_paths") in names
    assert ("Calculator", "store") in names
    assert not any("cmd" in (a.get("path") or "").lower() or "powershell" in (a.get("path") or "").lower()
                   or a["name"] in ("Terminal", "Uninstall Foo", "Gone") for a in found)
    calc = next(a for a in found if a["name"] == "Calculator")
    assert calc["aumid"] == "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App" and calc["suggested_id"] == "calculator"


def test_discovered_store_app_is_launched_through_the_shell_only_after_the_owner_adds_it(tmp_path: Path) -> None:
    env = V3(tmp_path)
    r = env.b.get("/api/computer/apps/discover")
    assert r.status_code == 200 and r.json()["suggestions"] == []  # not Windows: nothing to scan here
    r = env.patch("/api/computer/apps", {"id": "calc_store", "name": "Calculator", "accepts": "none",
                                         "aumid": "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App", "enabled": True})
    assert r.status_code == 200
    assert env.patch("/api/computer/apps", {"id": "bad", "aumid": "x; rm -rf /", "enabled": True}).status_code != 200
    ctx = ToolContext(conn=None, settings=env.settings, clock=env.clock, services=env.hub)
    env.hub.desktop.launch(ctx, "calc_store", None)
    assert env.desktop.launched[-1] == ["explorer.exe", r"shell:AppsFolder\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"]


# ---------------------------------------------------------------------------------------------- close
def test_close_window_is_polite_confirmed_and_limited_to_allowlisted_apps(tmp_path: Path) -> None:
    env = V3(tmp_path)
    turn = TurnContext(direct_user_message=True, scope_modes={"DESKTOP_CONTROL": "ask"}, services=env.hub)
    assert evaluate("close_window", {"window": "Visual Studio Code"}, REG, turn).decision is Decision.CONFIRM
    env.hub.desktop.configure_app("vscode", enabled=True)
    ctx = ToolContext(conn=None, settings=env.settings, clock=env.clock, services=env.hub, approved=True)
    spec = REG.get("close_window")
    with pytest.raises(ToolError) as err:  # Outlook is not on the owner's allowlist
        spec.handler(ctx, spec.args_model(window="Inbox - Mail"))
    assert err.value.code == "window_app_not_allowlisted"
    env.desktop.windows[1].title = "*main.py (unsaved) - Visual Studio Code"
    asked = spec.handler(ctx, spec.args_model(window="Visual Studio Code"))
    assert asked["closed"] is False and asked["dialog"]["buttons"] == ["Save", "Don't Save", "Cancel"]
    assert ("close_window", 101) in env.desktop.calls and any(w.handle == 101 for w in env.desktop.windows)
    env.desktop.dialog_list.clear()
    env.desktop.windows[1].title = "main.py - Visual Studio Code"
    closed = spec.handler(ctx, spec.args_model(window="Visual Studio Code"))
    assert closed["closed"] is True and not any(w.handle == 101 for w in env.desktop.windows)


# ---------------------------------------------------------------------------------------------- sequences
SEQ = [{"action": "launch", "app": "notepad"}, {"action": "wait", "seconds": 0.1},
       {"action": "type", "text": "Hallo Welt"}, {"action": "keys", "keys": ["ctrl", "s"]}]


def test_sequence_preview_scopes_and_guards(tmp_path: Path) -> None:
    env = V3(tmp_path)
    allow = {"DESKTOP_CONTROL": "ask", "APP_LAUNCH": "allow"}
    turn = TurnContext(direct_user_message=True, scope_modes=allow, services=env.hub)
    assert evaluate("desktop_sequence", {"steps": SEQ}, REG, turn).decision is Decision.CONFIRM
    off = TurnContext(direct_user_message=True, scope_modes={**allow, "DESKTOP_CONTROL": "off"}, services=env.hub)
    assert evaluate("desktop_sequence", {"steps": SEQ}, REG, off).decision is Decision.DENY
    blocked = TurnContext(direct_user_message=True, scope_modes=allow, services=env.hub, tool_modes={"type_text": "off"})
    result = evaluate("desktop_sequence", {"steps": SEQ}, REG, blocked)
    assert (result.decision, result.reason) == (Decision.DENY, "step_3_tool_off")
    missing = evaluate("desktop_sequence", {"steps": [{"action": "invoke", "window": "x"}]}, REG, turn)
    assert missing.decision is Decision.DENY and missing.reason == "step_1_needs_element"
    stopped = TurnContext(direct_user_message=True, scope_modes=allow, services=env.hub, automation_stopped=True)
    assert evaluate("desktop_sequence", {"steps": SEQ}, REG, stopped).decision is Decision.DENY
    spec = REG.get("desktop_sequence")
    preview = spec.preview(None, spec.args_model.model_validate({"steps": SEQ}), "en")  # type: ignore[arg-type]
    assert preview["steps"] == ["1. start notepad", "2. wait 0.1 s", "3. type 'Hallo Welt'", "4. press ctrl+s"]


def test_approved_sequence_runs_end_to_end_through_chat_and_approval(tmp_path: Path) -> None:
    env = V3(tmp_path, provider=Script(call("desktop_sequence", steps=SEQ), text("Done.")))
    env.scope("DESKTOP_CONTROL", "ask")  # the sequence asks once, with all steps shown
    body = env.post("/api/chat", {"message": "open notepad, type Hallo Welt and save"}).json()
    pending = [a for a in body["actions"] if a["status"] == "pending_approval"]
    assert len(pending) == 1 and not env.desktop.launched  # nothing ran before the approval
    decided = env.post(f"/api/approvals/{pending[0]['approval']['id']}",
                       {"session_id": body["session_id"], "decision": "approve"})
    assert decided.status_code == 200, decided.text
    names = [c[0] for c in env.desktop.calls]
    assert "launch" in names and "type_text" in names and "press_keys" in names
    assert names.index("launch") < names.index("type_text") < names.index("press_keys")


def test_sequence_stops_on_unverified_step_and_on_stop(tmp_path: Path) -> None:
    env = V3(tmp_path)
    env.hub.desktop.launch_wait_s = 0.3
    env.desktop.no_window_for.add("notepad.exe")
    ctx = ToolContext(conn=None, settings=env.settings, clock=env.clock, services=env.hub, approved=True)
    spec = REG.get("desktop_sequence")
    out = spec.handler(ctx, spec.args_model.model_validate({"steps": SEQ}))
    assert out["completed"] is False and out["stopped_at"] == 1 and out["reason"] == "step_not_verified"
    assert not any(c[0] == "type_text" for c in env.desktop.calls)
    env.desktop.no_window_for.clear()
    token = env.hub.stop.token("seq")
    ctx.cancel = token
    steps = [{"action": "wait", "seconds": 5}, {"action": "type", "text": "never"}]
    threading.Timer(0.2, lambda: env.hub.stop.stop()).start()
    started = time.monotonic()
    out = spec.handler(ctx, spec.args_model.model_validate({"steps": steps}))
    assert out["completed"] is False and out["reason"] == "stopped" and time.monotonic() - started < 2
    assert not any(c[0] == "type_text" and c[1] == "never" for c in env.desktop.calls)
    env.hub.stop.rearm()


# ---------------------------------------------------------------------------------------------- documents
def ctx_for(env: V3, preview: Any = None) -> ToolContext:
    return ToolContext(conn=None, settings=env.settings, clock=env.clock, services=env.hub, approved=True,
                       preview=preview, db=env.app.state.services.db)


def test_text_edit_shows_a_diff_keeps_a_backup_and_can_be_undone(tmp_path: Path) -> None:
    env = V3(tmp_path)
    work = env.folder("work")
    (work / "notes.md").write_text("# Plan\nMeeting on Monday\nBudget: 100\n", encoding="utf-8")
    spec = REG.get("edit_document")
    args = spec.args_model.model_validate({"path": "work/notes.md", "edits": [
        {"find": "Monday", "replace": "Tuesday"}, {"find": "100", "replace": "120"}]})
    preview = spec.preview(ctx_for(env), args, "en")
    assert "-Meeting on Monday" in preview["diff"] and "+Meeting on Tuesday" in preview["diff"]
    assert (work / "notes.md").read_text(encoding="utf-8").count("Monday") == 1  # preview changes nothing
    out = spec.handler(ctx_for(env, preview), args)
    assert out["replacements"] == [1, 1] and "Tuesday" in (work / "notes.md").read_text(encoding="utf-8")
    undo = REG.get("undo_file_batch")
    undo.handler(ctx_for(env), undo.args_model(batch_id=out["undo"]))
    assert (work / "notes.md").read_text(encoding="utf-8") == "# Plan\nMeeting on Monday\nBudget: 100\n"


def test_save_as_leaves_the_original_and_stale_previews_are_refused(tmp_path: Path) -> None:
    env = V3(tmp_path)
    work = env.folder("work")
    (work / "data.csv").write_text("name,city\nAli,Augsburg\n", encoding="utf-8")
    spec = REG.get("edit_document")
    args = spec.args_model.model_validate({"path": "work/data.csv", "save_as": "work/data-new.csv",
                                           "edits": [{"find": "Augsburg", "replace": "Ingolstadt"}]})
    preview = spec.preview(ctx_for(env), args, "en")
    (work / "data.csv").write_text("name,city\nAli,Augsburg\nBo,Augsburg\n", encoding="utf-8")  # changed meanwhile
    with pytest.raises(ToolError) as err:
        spec.handler(ctx_for(env, preview), args)
    assert err.value.code == "document_changed_since_preview" and not (work / "data-new.csv").exists()
    preview = spec.preview(ctx_for(env), args, "en")
    spec.handler(ctx_for(env, preview), args)
    assert (work / "data.csv").read_text(encoding="utf-8").count("Augsburg") == 2
    assert (work / "data-new.csv").read_text(encoding="utf-8").count("Ingolstadt") == 2
    with pytest.raises(ToolError) as err:
        spec.preview(ctx_for(env), spec.args_model.model_validate(
            {"path": "work/data.csv", "edits": [{"find": "Berlin", "replace": "x"}]}), "en")
    assert err.value.code == "edit_text_not_found"


def test_word_documents_are_edited_into_a_new_file(tmp_path: Path) -> None:
    import docx

    env = V3(tmp_path)
    work = env.folder("work")
    document = docx.Document()
    document.add_paragraph("Angebot für Firma Alpha")
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "Preis: 500 EUR"
    buf = io.BytesIO()
    document.save(buf)
    (work / "offer.docx").write_bytes(buf.getvalue())
    original = (work / "offer.docx").read_bytes()
    spec = REG.get("edit_document")
    args = spec.args_model.model_validate({"path": "work/offer.docx", "edits": [
        {"find": "Alpha", "replace": "Beta"}, {"find": "500", "replace": "550"}]})
    preview = spec.preview(ctx_for(env), args, "en")
    assert preview["target"] == "work/offer (edited).docx" and preview["original_kept"]
    assert "- Angebot für Firma Alpha" in preview["diff"] and "+ Angebot für Firma Beta" in preview["diff"]
    out = spec.handler(ctx_for(env, preview), args)
    assert (work / "offer.docx").read_bytes() == original
    edited = docx.Document(str(work / "offer (edited).docx"))
    assert edited.paragraphs[0].text == "Angebot für Firma Beta" and edited.tables[0].cell(0, 0).text == "Preis: 550 EUR"
    assert out["original_kept"] is True
    with pytest.raises(ToolError):  # the edited copy exists now: never overwritten
        spec.handler(ctx_for(env, spec.preview(ctx_for(env), args, "en")), args)


def test_edits_stay_inside_authorized_writable_folders(tmp_path: Path) -> None:
    env = V3(tmp_path)
    env.folder("readonly", access="read")
    (env.home / "readonly" / "a.txt").write_text("hello", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("hello", encoding="utf-8")
    spec = REG.get("edit_document")
    for path in ("readonly/a.txt", str(outside), "../outside.txt"):
        args = spec.args_model.model_validate({"path": path, "edits": [{"find": "hello", "replace": "x"}]})
        with pytest.raises(ToolError):
            spec.handler(ctx_for(env, spec.preview(ctx_for(env), args, "en") if path == "readonly/a.txt" else None),
                         args)
    assert outside.read_text(encoding="utf-8") == "hello"
    assert (env.home / "readonly" / "a.txt").read_text(encoding="utf-8") == "hello"
    env.folder("bin")
    (env.home / "bin" / "tool.exe").write_bytes(b"MZ")
    with pytest.raises(ToolError) as err:
        spec.preview(ctx_for(env), spec.args_model.model_validate(
            {"path": "bin/tool.exe", "edits": [{"find": "MZ", "replace": "x"}]}), "en")
    assert err.value.code == "unsupported_document_type"
    turn = TurnContext(direct_user_message=True, scope_modes={"FILE_WRITE": "allow"}, services=env.hub)
    assert evaluate("edit_document", {"path": "work/a.txt", "edits": [{"find": "a", "replace": "b"}]}, REG,
                    turn).decision is Decision.CONFIRM
