"""gb10-provision-api - provisioning control-plane for a fresh GB10.

This FastAPI app runs inside the ``gb10-provision`` Helm release on the
serving GB10. It is reached by:

* The PXE-booting target GB10 - pulls per-MAC cloud-init (``user-data`` /
  ``meta-data``), the ``sddc-onboard.service`` unit, the provisioning
  ``manifest.yaml`` (via nginx static alias), and POSTs onboard progress
  to ``/heartbeat`` at each stage.
* The host CLI / net-daemon admin UI - reads aggregated per-MAC state via
  ``/clients``.

Security model: ALL endpoints are unauthenticated. The 10.88.0.0/24 LAN is
the boundary - one host on, one host off, no route to WAN/AP. The container
binds ONLY to ``LAN_IP`` (passed by the Helm Deployment as the uvicorn
``--host``), so even a proxy misconfiguration cannot expose this surface on
the AP/WAN interfaces.

The app must run fully offline (no outbound network). The only filesystem it
writes is ``{DATA_PATH}/state/`` (read-modify-write of ``clients.json`` under
an ``fcntl.flock`` so concurrent heartbeats from re-tried onboards never lose
updates).

Stage names (``OnboardStage``) are a frozen cross-repo contract shared with
``sddc gb10 onboard``'s heartbeat producer. A typo on either side fails the
validation here with HTTP 400.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import subprocess
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from fastapi import FastAPI, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from jinja2 import StrictUndefined, Template
from pydantic import BaseModel, field_validator

logger = logging.getLogger("gb10-provision-api")

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

DATA_PATH = Path(os.environ.get("DATA_PATH", "/data/provision"))
LAN_IP = os.environ.get("LAN_IP", "10.88.0.1")

# Subpaths under DATA_PATH (resolved lazily so tests can point DATA_PATH at a
# tmp dir via env or the monkeypatchable module attribute).
_TEMPLATES_SUBDIR = "cloud-init-templates"
_STATE_SUBDIR = "state"
_CLIENTS_FILENAME = "clients.json"
_USER_DATA_TEMPLATE = "user-data.yaml.j2"
_ONBOARD_SERVICE_FILE = "sddc-onboard.service"
_MANIFEST_FILE = "manifest.yaml"

# Minimal autoinstall fallback used when the sddc-cli agent has not staged a
# real template yet. Enough to not abort the installer; logs a warning so the
# operator notices the real template is missing.
_FALLBACK_USER_DATA = """\
#cloud-config
autoinstall:
  version: 1
  # NOTE: served by gb10-provision-api FALLBACK template - the staged
  # {tmpl} was missing. This is a minimal placeholder.
  identity:
    hostname: gb10-pxe-{mac_slug}
    username: delldemo
    # (no interactive login; the real template injects SSH keys only)
    password: "$6$rounds=4096$saltsalt$3xampleHashPlaceholderOnlyDoNotUse0000000000000000000000000000000000000000000000000000000000"  # sddc-precommit: ignore
  ssh:
    install-server: true
"""


# --------------------------------------------------------------------------
# Onboard stage contract (shared with sddc gb10 onboard's heartbeat producer)
# --------------------------------------------------------------------------


class OnboardStage(str, Enum):
    """The exact, frozen set of onboard stage names.

    This is a cross-repo contract: ``sddc gb10 onboard`` emits these strings
    as it progresses, and this API validates every ``/heartbeat`` body against
    the set. Adding/renaming a value requires changing both sides in lockstep.
    """

    target_python_resolved = "target_python_resolved"
    system_deps = "system_deps"
    k3s_install = "k3s_install"
    clone_meeting_scribe = "clone_meeting_scribe"
    clone_autosre = "clone_autosre"
    configure_system = "configure_system"
    ap_survivability = "ap_survivability"
    venv_setup = "venv_setup"
    import_images = "import_images"
    helm_deploy = "helm_deploy"
    autosre_k3s_enable = "autosre_k3s_enable"
    meeting_scribe_k3s_enable = "meeting_scribe_k3s_enable"
    validate = "validate"
    complete = "complete"


class HeartbeatPhase(str, Enum):
    """Lifecycle phase of a single stage."""

    start = "start"
    ok = "ok"
    fail = "fail"


class Heartbeat(BaseModel):
    """Body of a ``POST /heartbeat`` from the onboarding GB10."""

    mac: str
    stage: OnboardStage
    phase: HeartbeatPhase
    detail: str | None = None

    @field_validator("mac")
    @classmethod
    def _normalize_mac(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("mac must not be empty")
        return normalized


# --------------------------------------------------------------------------
# Path helpers (read DATA_PATH at call time so tests can override it)
# --------------------------------------------------------------------------


def _data_path() -> Path:
    """Current data root.

    Re-reads the module attribute / env each call so a test fixture can point
    it at a tmp dir after import.
    """
    return Path(os.environ.get("DATA_PATH", str(DATA_PATH)))


def _templates_dir() -> Path:
    return _data_path() / _TEMPLATES_SUBDIR


def _state_dir() -> Path:
    return _data_path() / _STATE_SUBDIR


def _clients_path() -> Path:
    return _state_dir() / _CLIENTS_FILENAME


# --------------------------------------------------------------------------
# MAC resolution
# --------------------------------------------------------------------------


def _resolve_mac(request: Request, mac_query: str | None) -> str:
    """Resolve the requesting host's MAC.

    Prefers an explicit ``?mac=`` query (set by GRUB/cloud-init when known);
    otherwise resolves ``request.client.host`` to a MAC via the kernel ARP
    table (``/proc/net/arp``, falling back to the ``ip neigh`` command).
    Returns ``"unknown"`` if nothing resolves - never raises, so a missing ARP
    entry can't break the autoinstall fetch.
    """
    if mac_query:
        return mac_query.strip().lower()
    client_ip = request.client.host if request.client else None
    if not client_ip:
        return "unknown"
    mac = _arp_lookup(client_ip)
    return mac or "unknown"


def _arp_lookup(ip: str) -> str | None:
    """Resolve an IP to a MAC from the kernel neighbour table."""
    # /proc/net/arp: "IP address HW type Flags HW address Mask Device"
    arp = Path("/proc/net/arp")
    try:
        for line in arp.read_text().splitlines()[1:]:
            fields = line.split()
            if len(fields) >= 4 and fields[0] == ip:
                hw = fields[3].lower()
                if hw and hw != "00:00:00:00:00:00":
                    return hw
    except OSError:
        pass
    # Fall back to `ip neigh` (covers IPv6 / non-/proc environments).
    try:
        out = subprocess.run(
            ["ip", "neigh", "show", ip],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        for token in out.stdout.split():
            if token.count(":") == 5:
                return token.lower()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _mac_slug(mac: str) -> str:
    """Filesystem/hostname-safe form of a MAC (``aabbccddeeff``)."""
    return mac.replace(":", "").replace("-", "").lower() or "unknown"


# --------------------------------------------------------------------------
# clients.json - flock-protected, lost-update-safe state store
# --------------------------------------------------------------------------


def _read_clients_uncached(target: Path) -> dict:
    """Read clients.json bypassing any cache; tolerant of missing/corrupt."""
    if not target.exists():
        return {}
    try:
        data = json.loads(target.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _record_heartbeat(hb: Heartbeat, client_ip: str | None) -> dict:
    """Merge a heartbeat into clients.json under an exclusive flock.

    Cross-process/thread safety: the entire read-modify-write window (read
    uncached -> merge -> tmp-write -> atomic rename) is held under
    ``fcntl.flock(LOCK_EX)`` on a sibling lock file, so two concurrent
    onboards (or retried POSTs) can't each merge into a pre-other-write
    snapshot and clobber the loser's updates (lost-update).

    Returns the updated per-MAC record.
    """
    state_dir = _state_dir()
    state_dir.mkdir(parents=True, exist_ok=True)
    target = _clients_path()
    lock_path = target.with_suffix(target.suffix + ".lock")
    now = datetime.now(timezone.utc).isoformat()

    # ``open(..., "a")`` creates the lock file without truncating; the inode
    # carries the advisory lock, not its (empty) contents.
    with open(lock_path, "a") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        try:
            clients = _read_clients_uncached(target)
            record = clients.get(hb.mac) or {
                "mac": hb.mac,
                "ip": None,
                "hostname": None,
                "current_stage": None,
                "last_heartbeat": None,
                "stages": [],
            }
            if client_ip:
                record["ip"] = client_ip
            record["current_stage"] = hb.stage.value
            record["last_heartbeat"] = now
            record["stages"].append(
                {
                    "stage": hb.stage.value,
                    "phase": hb.phase.value,
                    "at": now,
                    "detail": hb.detail,
                }
            )
            clients[hb.mac] = record

            tmp = target.with_suffix(target.suffix + f".tmp.{os.getpid()}")
            tmp.write_text(json.dumps(clients, indent=2) + "\n")
            tmp.replace(target)
            return record
        finally:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)


def _list_clients() -> list[dict]:
    """Return all per-MAC records as a list (read-only, no lock needed)."""
    clients = _read_clients_uncached(_clients_path())
    return list(clients.values())


# --------------------------------------------------------------------------
# Cloud-init rendering
# --------------------------------------------------------------------------


def _ssh_authorized_keys() -> list[str]:
    """Management SSH public keys to install on the provisioned delladmin.

    Staged by `sddc gb10 serve up` at ``{DATA_PATH}/ssh_authorized_keys`` (one
    key per line) so the operator can later SSH delladmin@<target> over the
    admin WiFi for maintenance. Empty list if none staged (password SSH still
    works via set-identity.sh).
    """
    path = DATA_PATH / "ssh_authorized_keys"
    if not path.exists():
        return []
    keys = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            keys.append(line)
    return keys


def _render_user_data(mac: str, host: str | None = None) -> str:
    """Render the autoinstall user-data for a requesting MAC.

    Reads the Jinja2 template staged by the sddc-cli agent at
    ``{DATA_PATH}/cloud-init-templates/user-data.yaml.j2`` at request time. If
    it's missing, falls back to a minimal inline template and logs a warning.

    ``provisioning_server`` is derived from the request's ``Host`` header - i.e.
    the exact address the client used to reach us - so it never hardcodes a LAN
    IP and stays correct regardless of the server's current lease. ``LAN_IP`` is
    only a last-resort fallback when the header is absent.
    """
    tmpl_path = _templates_dir() / _USER_DATA_TEMPLATE
    server_host = host or LAN_IP
    ctx = {
        "mac": mac,
        "mac_slug": _mac_slug(mac),
        "lan_ip": LAN_IP,
        "hostname": f"gb10-pxe-{_mac_slug(mac)}",
        "provisioning_server": f"http://{server_host}",
        "ssh_authorized_keys": _ssh_authorized_keys(),
    }
    if tmpl_path.exists():
        # StrictUndefined: a template var the context doesn't supply is a hard
        # error here (caught below), not a silently-empty render that would
        # ship a broken autoinstall (e.g. empty provisioning_server URL).
        try:
            return Template(tmpl_path.read_text(), undefined=StrictUndefined).render(**ctx)
        except Exception:
            logger.exception("user-data template render failed; serving minimal fallback")
    else:
        logger.warning("staged user-data template missing at %s - serving minimal fallback", tmpl_path)
    return _FALLBACK_USER_DATA.format(mac_slug=ctx["mac_slug"], tmpl=tmpl_path)


# --------------------------------------------------------------------------
# FastAPI app + routes
# --------------------------------------------------------------------------

app = FastAPI(title="gb10-provision-api", docs_url=None, redoc_url=None)


@app.exception_handler(RequestValidationError)
def _validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Return HTTP 400 (not the FastAPI-default 422) for invalid request bodies.

    The heartbeat contract treats an unknown ``stage`` or ``phase`` as a hard
    client error: the cross-repo OnboardStage enum is out of sync. 400 makes
    that contract violation explicit to the onboarding producer.
    """
    return JSONResponse(
        status_code=400,
        content=jsonable_encoder({"detail": exc.errors(), "ok": False}),
    )


@app.get("/healthz")
def healthz() -> dict:
    """Liveness probe."""
    return {"ok": True, "surface": "gb10-provision-api"}


@app.get("/cloud-init/user-data")
def cloud_init_user_data(
    request: Request, mac: str | None = Query(default=None)
) -> Response:
    """Render the autoinstall user-data for the requesting/queried MAC."""
    resolved = _resolve_mac(request, mac)
    body = _render_user_data(resolved, host=request.headers.get("host"))
    return PlainTextResponse(body, media_type="text/cloud-config")


@app.get("/cloud-init/meta-data")
def cloud_init_meta_data(
    request: Request, mac: str | None = Query(default=None)
) -> Response:
    """Static NoCloud meta-data keyed on the requesting/queried MAC."""
    resolved = _resolve_mac(request, mac)
    body = f"instance-id: gb10-pxe-{_mac_slug(resolved)}\n"
    return PlainTextResponse(body, media_type="text/plain")


@app.get("/onboard.service")
def onboard_service() -> Response:
    """Return the staged ``sddc-onboard.service`` systemd unit verbatim."""
    unit = _templates_dir() / _ONBOARD_SERVICE_FILE
    if not unit.exists():
        return PlainTextResponse(
            f"onboard.service not staged at {unit}", status_code=404
        )
    return PlainTextResponse(unit.read_text(), media_type="text/plain")


@app.get("/manifest.yaml")
def manifest() -> Response:
    """Return the provisioning manifest verbatim.

    nginx normally serves this as a static alias; this route exists so the
    document is reachable even if the static path is misconfigured.
    """
    doc = _data_path() / _MANIFEST_FILE
    if not doc.exists():
        return PlainTextResponse(
            f"manifest.yaml not staged at {doc}", status_code=404
        )
    return PlainTextResponse(doc.read_text(), media_type="text/yaml")


@app.post("/heartbeat")
def heartbeat(hb: Heartbeat, request: Request) -> Response:
    """Record an onboard-stage heartbeat from the provisioning GB10.

    Pydantic validates ``stage`` against :class:`OnboardStage` and ``phase``
    against :class:`HeartbeatPhase`; an unknown value yields HTTP 422 from
    FastAPI by default. We additionally surface a 400 with a clear message for
    the enum mismatch so the cross-repo contract failure is unambiguous.
    """
    client_ip = request.client.host if request.client else None
    record = _record_heartbeat(hb, client_ip)
    return JSONResponse({"ok": True, "mac": hb.mac, "record": record})


@app.get("/clients")
def clients() -> dict:
    """Return current per-MAC onboarding state."""
    return {"clients": _list_clients()}
