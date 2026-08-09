"""Shared fixtures for gb10-provision-api tests.

Points ``DATA_PATH`` at a per-test tmp dir BEFORE the app module is imported
so the state store / template lookups resolve under the sandbox, and makes the
``app.py`` module (which lives one directory up, not in a package) importable.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

_APP_DIR = Path(__file__).resolve().parent.parent
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))


@pytest.fixture
def app_module(tmp_path, monkeypatch):
    """Import ``app`` with ``DATA_PATH`` pointed at a fresh tmp dir.

    Re-imports the module per test so the module-level ``DATA_PATH`` constant
    picks up the env override; the path helpers also re-read the env each call,
    so either path works.
    """
    data_path = tmp_path / "provision"
    (data_path / "state").mkdir(parents=True)
    (data_path / "cloud-init-templates").mkdir(parents=True)
    monkeypatch.setenv("DATA_PATH", str(data_path))
    monkeypatch.setenv("LAN_IP", "10.88.0.1")

    sys.modules.pop("app", None)
    module = importlib.import_module("app")
    module = importlib.reload(module)
    module.DATA_PATH = data_path
    return module
