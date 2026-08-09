# gb10-dnsmasq - DHCP + TFTP for PXE-booting a fresh GB10 over the
# isolated 10.88.0.0/24 LAN.
#
# Built locally and imported into k3s containerd by
# `sddc gb10 serve build-images` (tag: sddcinfo/gb10-dnsmasq:dev).
#
# All daemon flags (--interface, --bind-interfaces, --listen-address,
# --dhcp-range, EFI dhcp-match, ...) are supplied by the Helm
# Deployment, NOT baked here - the LAN iface/IP are only known at
# `serve up` time.
# Pinned: alpine 3.23.4 (latest stable, validated 2026-05-28).
FROM alpine:3.23.4@sha256:5b10f432ef3da1b8d4c7eb6c487f2f5a8f096bc91145e68878dd4a5019afde11

# tini reaps the dnsmasq child so the pod terminates cleanly on SIGTERM.
# iproute2 gives the gb10-provision.lanInit initContainer (which reuses this
# image) a full /sbin/ip - alpine busybox lacks `ip addr replace`.
RUN apk add --no-cache dnsmasq tini iproute2

# Helm passes every dnsmasq arg; tini just supervises the process.
ENTRYPOINT ["/sbin/tini", "--", "dnsmasq"]
