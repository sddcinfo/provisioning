"""Heartbeat stage/phase enum contract tests.

Every valid OnboardStage value must be accepted (200). An unknown stage or an
unknown phase must be rejected with HTTP 400 - the cross-repo OnboardStage
enum is the contract, and a mismatch should fail loudly rather than silently
record a bogus stage.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

_VALID_STAGES = [
    "target_python_resolved",
    "system_deps",
    "k3s_install",
    "clone_meeting_scribe",
    "clone_autosre",
    "configure_system",
    "ap_survivability",
    "venv_setup",
    "import_images",
    "helm_deploy",
    "autosre_k3s_enable",
    "meeting_scribe_k3s_enable",
    "validate",
    "complete",
]


def test_every_valid_stage_accepted(app_module):
    client = TestClient(app_module.app)
    for stage in _VALID_STAGES:
        resp = client.post(
            "/heartbeat",
            json={"mac": "aa:bb:cc:dd:ee:ff", "stage": stage, "phase": "ok"},
        )
        assert resp.status_code == 200, f"{stage}: {resp.status_code} {resp.text}"
        body = resp.json()
        assert body["ok"] is True
        assert body["record"]["current_stage"] == stage


def test_all_onboard_stage_enum_values_covered(app_module):
    """The test's stage list must match the app's enum exactly (no drift)."""
    enum_values = {s.value for s in app_module.OnboardStage}
    assert enum_values == set(_VALID_STAGES)


def test_every_valid_phase_accepted(app_module):
    client = TestClient(app_module.app)
    for phase in ("start", "ok", "fail"):
        resp = client.post(
            "/heartbeat",
            json={"mac": "aa:bb:cc:dd:ee:ff", "stage": "validate", "phase": phase},
        )
        assert resp.status_code == 200, f"{phase}: {resp.status_code} {resp.text}"


def test_unknown_stage_rejected_400(app_module):
    client = TestClient(app_module.app)
    resp = client.post(
        "/heartbeat",
        json={"mac": "aa:bb:cc:dd:ee:ff", "stage": "not_a_real_stage", "phase": "ok"},
    )
    assert resp.status_code == 400, resp.text


def test_unknown_phase_rejected_400(app_module):
    client = TestClient(app_module.app)
    resp = client.post(
        "/heartbeat",
        json={"mac": "aa:bb:cc:dd:ee:ff", "stage": "validate", "phase": "halfway"},
    )
    assert resp.status_code == 400, resp.text


def test_clients_endpoint_returns_recorded_state(app_module):
    client = TestClient(app_module.app)
    client.post(
        "/heartbeat",
        json={"mac": "aa:bb:cc:dd:ee:ff", "stage": "system_deps", "phase": "start"},
    )
    resp = client.get("/clients")
    assert resp.status_code == 200
    clients = resp.json()["clients"]
    assert len(clients) == 1
    rec = clients[0]
    assert rec["mac"] == "aa:bb:cc:dd:ee:ff"
    assert rec["current_stage"] == "system_deps"
    assert rec["stages"][0]["phase"] == "start"


def test_healthz(app_module):
    client = TestClient(app_module.app)
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "surface": "gb10-provision-api"}
