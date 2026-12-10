from __future__ import annotations

import logging

import pytest

from app.audit import RedactingFilter, redact, register_secret, safe_name


@pytest.mark.parametrize(
    ("raw", "leak"),
    [
        ("key is sk-ant-api03-abcdefghijklmnop", "sk-ant-api03-abcdefghijklmnop"),
        ("Authorization: Bearer abcdef123456789", "abcdef123456789"),
        ("api_key=supersecretvalue123", "supersecretvalue123"),
        ("password: hunter2hunter2", "hunter2hunter2"),
        ("x-csrf-token=AbCdEf123456", "AbCdEf123456"),
    ],
)
def test_redact_patterns(raw: str, leak: str) -> None:
    cleaned = redact(raw)
    assert leak not in cleaned and "[REDACTED]" in cleaned


def test_registered_secrets_are_redacted() -> None:
    register_secret("my-runtime-token-0001")
    assert redact("token my-runtime-token-0001 here") == "token [REDACTED] here"


def test_normal_text_untouched() -> None:
    assert redact("Add a task: Study integration") == "Add a task: Study integration"


def test_logging_filter_rewrites_records() -> None:
    record = logging.LogRecord("jarvis", logging.INFO, __file__, 1, "using %s", ("sk-abcdefghijklmnopq",), None)
    RedactingFilter().filter(record)
    assert "sk-abcdefghijklmnopq" not in record.getMessage()


@pytest.mark.parametrize("name", ["rm -rf /; echo sk-abc", "x" * 65, "名字", ""])
def test_unsafe_names_are_not_stored_verbatim(name: str) -> None:
    assert safe_name(name) == "invalid_name"


def test_safe_names_pass() -> None:
    assert safe_name("create_task") == "create_task"
    assert safe_name(None) is None
