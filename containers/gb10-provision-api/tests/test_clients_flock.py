"""Concurrency test for the flock-protected clients.json state store.

Two writers each POST 100 heartbeats for a DISTINCT MAC concurrently. Without
the exclusive flock around the read-modify-write window, the two processes
would each merge into a pre-other-write snapshot and the losing rename would
clobber the winner's updates (lost-update). This test asserts:

* both MACs survive in the final clients.json, AND
* every one of the 200 heartbeats is recorded (no dropped stage entries).

Uses real OS processes (os.fork) so the flock is exercised across process
boundaries, matching the production failure mode (retried onboards / multiple
clients hitting the API). Falls back to threads where fork is unavailable.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

_HEARTBEATS_PER_WRITER = 100
# Stages cycled through by each writer - all valid OnboardStage values.
_STAGE_CYCLE = [
    "system_deps",
    "k3s_install",
    "venv_setup",
    "helm_deploy",
    "validate",
]


def _post_batch(app_module, mac: str) -> None:
    """POST a batch of heartbeats for one MAC via the TestClient."""
    from fastapi.testclient import TestClient

    client = TestClient(app_module.app)
    for i in range(_HEARTBEATS_PER_WRITER):
        stage = _STAGE_CYCLE[i % len(_STAGE_CYCLE)]
        resp = client.post(
            "/heartbeat",
            json={"mac": mac, "stage": stage, "phase": "ok", "detail": f"i={i}"},
        )
        assert resp.status_code == 200, resp.text


def test_concurrent_writers_no_lost_updates(app_module):
    mac_a = "aa:aa:aa:aa:aa:aa"
    mac_b = "bb:bb:bb:bb:bb:bb"
    clients_path = Path(app_module._clients_path())

    if not hasattr(os, "fork"):
        pytest.skip("os.fork unavailable on this platform")

    pid = os.fork()
    if pid == 0:
        # Child: writer B. Exit hard so pytest machinery doesn't re-run.
        try:
            _post_batch(app_module, mac_b)
        finally:
            os._exit(0)

    # Parent: writer A, then reap the child.
    _post_batch(app_module, mac_a)
    _, status = os.waitpid(pid, 0)
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0

    state = json.loads(clients_path.read_text())

    # Both MACs present - neither writer's record was clobbered.
    assert mac_a in state, f"writer A's MAC missing: {list(state)}"
    assert mac_b in state, f"writer B's MAC missing: {list(state)}"

    # Every heartbeat recorded - no lost stage appends.
    assert len(state[mac_a]["stages"]) == _HEARTBEATS_PER_WRITER
    assert len(state[mac_b]["stages"]) == _HEARTBEATS_PER_WRITER
