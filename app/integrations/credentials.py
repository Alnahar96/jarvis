"""Credential storage (0.7.0): API keys, tokens and OAuth refresh tokens never go into .env, the database, logs,
audit records, memory, reports or chat.

Backends, chosen by JARVIS_CREDENTIAL_STORE (auto | windows | keyring | memory):
- windows: Windows Credential Manager through advapi32 (CredWriteW / CredReadW / CredDeleteW / CredEnumerateW),
  type GENERIC, persisted per Windows user and protected by Windows (DPAPI). Values longer than one credential blob
  are split into numbered parts. Implemented with ctypes - NOT yet run on Windows (manual check MAN-31).
- keyring: the `keyring` package if installed and it has a real backend (macOS Keychain, Secret Service ...).
- memory: kept only while JARVIS runs (tests; or when no secure store exists - the UI says so).
`auto` = windows on Windows, else keyring if usable, else memory. There is deliberately no plaintext-file backend.

Every value read or written is registered for redaction (crash reports, diagnostics, provider payloads).
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any, Protocol

PREFIX = "jarvis:"
_SECRETS: set[str] = set()
_LOCK = threading.Lock()


def remember_secret(value: str) -> None:
    """Every secret JARVIS handles is redacted from logs, error details, crash reports and diagnostics."""
    if isinstance(value, str) and len(value) >= 8:
        with _LOCK:
            _SECRETS.add(value)
        try:
            from ..audit import register_secret

            register_secret(value)
        except Exception:  # noqa: BLE001 - redaction registry unavailable (e.g. doctor without the app)
            pass


def known_secrets() -> list[str]:
    with _LOCK:
        return sorted(_SECRETS, key=len, reverse=True)


def _register(value: Any) -> None:
    if isinstance(value, str):
        remember_secret(value)
    elif isinstance(value, dict):
        for item in value.values():
            _register(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _register(item)


class Backend(Protocol):
    name: str
    persistent: bool

    def read(self, key: str) -> str | None: ...
    def write(self, key: str, value: str) -> None: ...
    def delete(self, key: str) -> None: ...
    def keys(self) -> list[str]: ...


class MemoryBackend:
    name = "memory"
    persistent = False

    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    def read(self, key: str) -> str | None:
        return self._data.get(key)

    def write(self, key: str, value: str) -> None:
        self._data[key] = value

    def delete(self, key: str) -> None:
        self._data.pop(key, None)

    def keys(self) -> list[str]:
        return sorted(self._data)


class WindowsCredentialBackend:
    """Windows Credential Manager (generic credentials) via ctypes."""

    name = "windows"
    persistent = True
    CRED_TYPE_GENERIC = 1
    CRED_PERSIST_LOCAL_MACHINE = 2
    MAX_BLOB = 2560  # CRED_MAX_CREDENTIAL_BLOB_SIZE (5 * 512 bytes)
    ERROR_NOT_FOUND = 1168

    def __init__(self, advapi32: Any = None) -> None:
        import ctypes
        from ctypes import wintypes

        self.ctypes = ctypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                        ("Comment", wintypes.LPWSTR), ("LastWritten", FILETIME),
                        ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
                        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                        ("UserName", wintypes.LPWSTR)]

        self.CREDENTIAL = CREDENTIAL
        self.api = advapi32 if advapi32 is not None else ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
        self.api.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
        self.api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                       ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
        self.api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self.api.CredEnumerateW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                            ctypes.POINTER(ctypes.POINTER(ctypes.POINTER(CREDENTIAL)))]
        self.api.CredFree.argtypes = [ctypes.c_void_p]

    def _write_one(self, target: str, blob: bytes) -> None:
        ctypes = self.ctypes
        cred = self.CREDENTIAL()
        cred.Type = self.CRED_TYPE_GENERIC
        cred.TargetName = target
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(ctypes.create_string_buffer(blob, len(blob)), ctypes.POINTER(ctypes.c_char))
        cred.Persist = self.CRED_PERSIST_LOCAL_MACHINE
        cred.UserName = "JARVIS"
        if not self.api.CredWriteW(ctypes.byref(cred), 0):
            raise OSError(ctypes.get_last_error(), "CredWriteW failed")

    def _read_one(self, target: str) -> bytes | None:
        ctypes = self.ctypes
        pcred = ctypes.POINTER(self.CREDENTIAL)()
        if not self.api.CredReadW(target, self.CRED_TYPE_GENERIC, 0, ctypes.byref(pcred)):
            return None
        try:
            size = pcred.contents.CredentialBlobSize
            return ctypes.string_at(pcred.contents.CredentialBlob, size)
        finally:
            self.api.CredFree(pcred)

    def read(self, key: str) -> str | None:
        first = self._read_one(key)
        if first is None:
            return None
        head = json.loads(first.decode("utf-8"))
        if not isinstance(head, dict) or "parts" not in head:
            return first.decode("utf-8")
        chunks = [self._read_one(f"{key}#{i}") or b"" for i in range(1, int(head["parts"]) + 1)]
        return b"".join(chunks).decode("utf-8")

    def write(self, key: str, value: str) -> None:
        self.delete(key)
        data = value.encode("utf-8")
        if len(data) <= self.MAX_BLOB:
            self._write_one(key, data)
            return
        parts = [data[i:i + self.MAX_BLOB] for i in range(0, len(data), self.MAX_BLOB)]
        for i, part in enumerate(parts, 1):
            self._write_one(f"{key}#{i}", part)
        self._write_one(key, json.dumps({"parts": len(parts)}).encode("utf-8"))

    def delete(self, key: str) -> None:
        head = self._read_one(key)
        parts = 0
        if head is not None:
            try:
                parsed = json.loads(head.decode("utf-8"))
                parts = int(parsed.get("parts", 0)) if isinstance(parsed, dict) else 0
            except (ValueError, UnicodeDecodeError):
                parts = 0
        for target in [key, *(f"{key}#{i}" for i in range(1, parts + 1))]:
            self.api.CredDeleteW(target, self.CRED_TYPE_GENERIC, 0)

    def keys(self) -> list[str]:
        ctypes = self.ctypes
        from ctypes import wintypes

        count = wintypes.DWORD()
        creds = ctypes.POINTER(ctypes.POINTER(self.CREDENTIAL))()
        if not self.api.CredEnumerateW(PREFIX + "*", 0, ctypes.byref(count), ctypes.byref(creds)):
            return []
        try:
            names = [creds[i].contents.TargetName for i in range(count.value)]
        finally:
            self.api.CredFree(creds)
        return sorted(n for n in names if "#" not in n)


class KeyringBackend:
    name = "keyring"
    persistent = True
    SERVICE = "JARVIS"

    def __init__(self) -> None:
        import keyring  # type: ignore[import-not-found]

        backend = keyring.get_keyring()
        if getattr(backend, "priority", 0) <= 0 or "fail" in type(backend).__module__.lower():
            raise RuntimeError("keyring has no usable backend")
        self.keyring = keyring
        self._index_key = PREFIX + "__index__"

    def _index(self) -> list[str]:
        raw = self.keyring.get_password(self.SERVICE, self._index_key)
        return json.loads(raw) if raw else []

    def read(self, key: str) -> str | None:
        return self.keyring.get_password(self.SERVICE, key)

    def write(self, key: str, value: str) -> None:
        self.keyring.set_password(self.SERVICE, key, value)
        index = set(self._index()) | {key}
        self.keyring.set_password(self.SERVICE, self._index_key, json.dumps(sorted(index)))

    def delete(self, key: str) -> None:
        try:
            self.keyring.delete_password(self.SERVICE, key)
        except Exception:  # noqa: BLE001 - not present
            pass
        index = [k for k in self._index() if k != key]
        self.keyring.set_password(self.SERVICE, self._index_key, json.dumps(index))

    def keys(self) -> list[str]:
        return self._index()


def choose_backend(setting: str = "auto") -> Backend:
    setting = (setting or "auto").lower()
    if setting == "memory":
        return MemoryBackend()
    if setting == "windows" or (setting == "auto" and os.name == "nt"):
        return WindowsCredentialBackend()
    if setting in ("keyring", "auto"):
        try:
            return KeyringBackend()
        except Exception:  # noqa: BLE001 - not installed / no backend
            if setting == "keyring":
                raise
    return MemoryBackend()


class CredentialStore:
    def __init__(self, backend: Backend | None = None) -> None:
        self.backend = backend or MemoryBackend()
        self._lock = threading.Lock()
        self._cache: dict[str, Any] = {}

    @staticmethod
    def key(connector: str, kind: str) -> str:
        return f"{PREFIX}{connector}:{kind}"

    def get(self, connector: str, kind: str) -> Any:
        key = self.key(connector, kind)
        with self._lock:
            if key in self._cache:
                return self._cache[key]
            raw = self.backend.read(key)
            value = json.loads(raw) if raw else None
            if value is not None:
                self._cache[key] = value
                _register(value)
            return value

    def set(self, connector: str, kind: str, value: Any) -> None:
        key = self.key(connector, kind)
        _register(value)
        with self._lock:
            self.backend.write(key, json.dumps(value))
            self._cache[key] = value

    def delete(self, connector: str, kind: str | None = None) -> None:
        with self._lock:
            targets = [self.key(connector, kind)] if kind else \
                [k for k in self.backend.keys() if k.startswith(f"{PREFIX}{connector}:")]
            for key in targets:
                self.backend.delete(key)
                self._cache.pop(key, None)

    def has(self, connector: str, kind: str) -> bool:
        return self.get(connector, kind) is not None

    def kinds(self, connector: str) -> list[str]:
        prefix = f"{PREFIX}{connector}:"
        return sorted(k[len(prefix):] for k in self.backend.keys() if k.startswith(prefix))

    def status(self) -> dict[str, Any]:
        return {"backend": self.backend.name, "persistent": self.backend.persistent,
                "note": None if self.backend.persistent else
                "credentials are kept only while JARVIS runs (no secure store available)"}
