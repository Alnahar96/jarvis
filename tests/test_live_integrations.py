"""Opt-in live checks against real services (JARVIS_LIVE_TESTS=1). Free, read-only, no account needed.

Only GitHub's public, unauthenticated REST API is checked here. Every other connector needs the owner's own
account (OAuth or keys) and stays "mocked" until the owner runs it - see docs/INTEGRATIONS.md.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.integrations.errors import IntegrationError
from tests.test_v7_integrations import Env

pytestmark = pytest.mark.skipif(os.environ.get("JARVIS_LIVE_TESTS") != "1", reason="set JARVIS_LIVE_TESTS=1")


def live_env(tmp_path: Path) -> Env:
    from app.integrations.http import urllib_transport

    env = Env(tmp_path)
    env.m.transport = urllib_transport  # the real network (through the egress gate and host allowlist)
    env.m.configure("github", enabled=True)
    return env


def test_github_public_reads_live(tmp_path: Path) -> None:
    env = live_env(tmp_path)
    health = env.m.health("github")
    assert health["ok"] is True and health["authenticated"] is False, health
    info = env.m.call("github", "repo_info", {"repo": "python/cpython"})["result"]
    assert info["full_name"] == "python/cpython" and info["private"] is False
    issues = env.m.call("github", "list_issues", {"repo": "python/cpython", "max_results": 3})["result"]["issues"]
    assert 1 <= len(issues) <= 3 and all(isinstance(i["number"], int) for i in issues)
    readme = env.m.call("github", "read_file", {"repo": "python/cpython", "path": "README.rst"})["result"]
    assert "Python" in readme["text"]
    with pytest.raises(IntegrationError) as err:
        env.m.call("github", "repo_info", {"repo": "python/this-repository-does-not-exist-xyz"})
    assert err.value.code == "not_found"
