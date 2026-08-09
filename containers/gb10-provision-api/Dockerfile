# gb10-provision-api - FastAPI surface that renders per-MAC cloud-init,
# serves the onboard.service unit + manifest, and records onboard
# heartbeats from the freshly-provisioned GB10.
#
# Built locally and imported into k3s containerd by
# `sddc gb10 serve build-images` (tag: sddcinfo/gb10-provision-api:dev).
#
# No hardcoded CMD args: the Helm Deployment passes
# `uvicorn app:app --host $(LAN_IP) --port $(PORT)` so the API binds
# ONLY to the LAN IP (never 0.0.0.0).
# Pinned: python 3.14.5-alpine (latest 3.14, matches the sddc stack; 2026-05-28).
FROM python:3.14.5-alpine@sha256:5a824eb82cc75361f98611f3cfc5091ea33f10a6ccea4d4ebdabbc523b9a1614

# Runtime deps pinned to latest (validated 2026-05-28). Plain uvicorn (no
# [standard] extra) so the musl/alpine build needs no uvloop/httptools wheels.
RUN pip install --no-cache-dir \
        "fastapi==0.136.3" \
        "uvicorn==0.48.0" \
        "jinja2==3.1.6" \
        "pydantic==2.13.4" \
        "pyyaml==6.0.3"

WORKDIR /app
COPY app.py /app/app.py

# Drop privileges: the API only needs to write {DATA_PATH}/state/, which
# the hostPath volume is chmod'd for. Binding to a LAN IP on a high port
# (8080) needs no extra capability.
USER nobody
