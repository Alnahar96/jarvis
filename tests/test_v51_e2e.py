"""0.5.1 finding 3 with a real process crash: after a batch is interrupted, the model does the same thing by hand
with another tool. The uncertain effect is bound to the folder it was changing, so nothing runs without the owner;
an unrelated change in another folder still runs. JARVIS runs as `python -m app` and dies by os._exit."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e_harness import FakeOllama, JarvisProcess, say, tool, tools
from tests.test_v5_e2e import resume

pytestmark = pytest.mark.e2e


@pytest.fixture
def model() -> Iterator[FakeOllama]:
    fake = FakeOllama()
    yield fake
    fake.close()


@pytest.fixture
def jarvis(tmp_path: Path, model: FakeOllama) -> Iterator[JarvisProcess]:
    proc = JarvisProcess(tmp_path, model)
    yield proc
    proc.kill()


def test_after_a_crash_an_equivalent_change_by_another_tool_waits_for_the_owner(
        jarvis: JarvisProcess, model: FakeOllama) -> None:
    jarvis.start(JARVIS_FAULT_INJECTION="after_effect_2:organize_folder")
    inbox = jarvis.folder("inbox")
    other = jarvis.folder("other")
    for name in ("a.pdf", "b.txt", "c.csv"):
        (inbox / name).write_bytes(b"%PDF-1.4 x" if name.endswith(".pdf") else b"x")
    model.push(tool("organize_folder", path="inbox", strategy="by_type"))
    reply = jarvis.chat("Organize my inbox folder by type")
    approval_id = reply["actions"][0]["approval"]["id"]
    with pytest.raises(Exception):  # noqa: B017 - JARVIS dies inside the approved batch
        jarvis.approve(approval_id)
    jarvis.wait_exit()
    jarvis.start(JARVIS_FAULT_INJECTION="")
    jarvis.scope("FILE_WRITE", "allow")  # moves and new files would normally run without asking
    before = sorted(p.relative_to(inbox).as_posix() for p in inbox.rglob("*") if p.is_file())
    left = next(p for p in before if "/" not in p)  # a file the batch had not moved yet
    # after the restart the model "finishes the job by hand": another tool, other arguments - plus one unrelated
    # change in another folder
    model.push(tools(("move_file", {"source": f"inbox/{left}", "target": f"inbox/{left}.moved"}),
                     ("write_text_file", {"path": "other/log.txt", "content": "unrelated"})),
               say("Finished."))
    resumed = resume(jarvis, reply["run_id"])
    assert resumed["run_state"] == "awaiting_approval"
    pending = [a for a in jarvis.run(reply["run_id"])["approvals"] if a["status"] == "pending"]
    assert [a["tool"] for a in pending] == ["move_file"]
    assert pending[0]["summary"].startswith("Changes something an interrupted action may already have changed")
    after = sorted(p.relative_to(inbox).as_posix() for p in inbox.rglob("*") if p.is_file())
    assert after == before                                  # nothing in the uncertain folder changed
    assert (other / "log.txt").read_text(encoding="utf-8") == "unrelated"  # unrelated work went on
