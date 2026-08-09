{{/*
Expand the name of the chart.
*/}}
{{- define "gb10-provision.name" -}}
{{- .Chart.Name | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "gb10-provision.labels" -}}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels for a given component
*/}}
{{- define "gb10-provision.selectorLabels" -}}
app.kubernetes.io/name: {{ include "gb10-provision.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{/*
lanInit - mode-aware initContainer that establishes the LAN-IP precondition and
publishes the *live* bind address to a shared volume (/run/lan/ip) for the main
(host-networked) container to read. Runs on every pod (re)start, so addressing
self-heals across reboots AND across an iface-IP change (the NM dispatcher rolls
the pods; the fresh initContainer re-discovers and republishes - see serve.py).

  direct: idempotently (re)assert {{ .Values.lanIp }}/24, then publish it.
          Needs NET_ADMIN (mutates host networking) - granted ONLY here.
  proxy:  wait for the iface to have ANY IPv4, then publish whatever it actually
          is (NOT a baked value) so nginx/api bind the current lease, not a
          stale rendered IP. Unprivileged.

Reuses .Values.dnsmasq.image (has iproute2). Pods are already hostNetwork:true,
so the initContainer shares the host netns. Mounts the shared lan-ip emptyDir.
*/}}
{{- define "gb10-provision.lanInit" -}}
- name: lan-setup
  image: {{ .Values.dnsmasq.image }}
{{- if eq .Values.dnsmasq.mode "direct" }}
  securityContext:
    capabilities:
      add:
        - NET_ADMIN
{{- end }}
  command: ["/bin/sh", "-ec"]
  args:
    - |
      IFACE="{{ .Values.lanIface }}"
      LANIP="{{ .Values.lanIp }}"
      MODE="{{ .Values.dnsmasq.mode }}"
      if [ "$MODE" = "direct" ]; then
        echo "direct: ensuring $LANIP/24 on $IFACE"
        ip link set dev "$IFACE" up || true
        ip addr replace "$LANIP/24" dev "$IFACE"
        BIND_IP="$LANIP"
      else
        echo "proxy: waiting for an IPv4 on $IFACE"
        BIND_IP=""
        i=0
        while [ "$i" -lt 60 ]; do
          BIND_IP=$(ip -4 -o addr show dev "$IFACE" | sed -n 's#.*inet \([0-9.]*\)/.*#\1#p' | head -1)
          [ -n "$BIND_IP" ] && break
          i=$((i + 1)); sleep 2
        done
        if [ -z "$BIND_IP" ]; then
          echo "no IPv4 on $IFACE after 120s - is the link up / lease acquired?" >&2
          exit 1
        fi
      fi
      printf '%s' "$BIND_IP" > /run/lan/ip
      echo "lan-setup: bind IP = $BIND_IP (published to /run/lan/ip)"
      ip -4 -o addr show dev "$IFACE"
  volumeMounts:
    - name: lan-ip
      mountPath: /run/lan
{{- end }}

{{/*
lanIpVolume / lanIpMount - the shared emptyDir that lanInit writes the live bind
IP into and nginx/provision-api read at startup. Memory-backed, tiny.
*/}}
{{- define "gb10-provision.lanIpVolume" -}}
- name: lan-ip
  emptyDir:
    medium: Memory
    sizeLimit: 1Mi
{{- end }}

{{- define "gb10-provision.lanIpMount" -}}
- name: lan-ip
  mountPath: /run/lan
  readOnly: true
{{- end }}

{{/*
nginxConf - the nginx.conf body, rendered into the ConfigMap AND hashed into the
deployment's checksum/config annotation so ANY content change (a new location, a
header, a port) rolls the pod. ${LAN_IP} stays a literal envsubst placeholder
(filled at container start from the live IP), so a lease change does NOT alter
this hash - that path is handled by the NM dispatcher rolling the pods.
Defining it here (not self-including the deployment file) avoids the Helm
recursion that a `include $.Template.BasePath/deployment-nginx.yaml` would hit.
*/}}
{{- define "gb10-provision.nginxConf" -}}
events {}
http {
  server {
    # HTTP-only, bound to the live LAN IP. meeting-scribe already owns the
    # wildcard 0.0.0.0:443, so a :443 listener can't bind; provisioning traffic
    # is plain HTTP over the isolated LAN regardless. Binding the specific IP
    # (not 0.0.0.0) keeps it off the WiFi AP / WAN.
    listen ${LAN_IP}:{{ .Values.nginxHttpPort }};
    server_name ${LAN_IP};
    root /data/provision/www;
    autoindex on;
    location /casper/      { alias /data/provision/www/casper/; autoindex on; }
    location /oemdata/     { alias /data/provision/www/oemdata/; autoindex on; }
    location /grub/        { alias /data/provision/www/grub/;    autoindex on; }
    location /repos/       { alias /data/provision/repos/;       autoindex on; }
    location /wheels/      { alias /data/provision/wheels/;      autoindex on; }
    location /images/      { alias /data/provision/images/;      autoindex on; }
    location /bin/         { alias /data/provision/bin/;         autoindex on; }
    # 100%-offline caches served on the LAN (no internet on the target).
    location /hf/          { alias /data/provision/hf/;          autoindex on; }
    location /mise/        { alias /data/provision/mise/;        autoindex on; }
    location /apt/         { alias /data/provision/apt/;         autoindex on; }
    location /fwupd/       { alias /data/provision/fwupd/;       autoindex on; }
    location /manifest.yaml { alias /data/provision/manifest.yaml; }
    # Proxy dynamic cloud-init + heartbeat to provision-api. Forward the client's
    # Host (the address it used to reach us) so the API renders provisioning_server
    # dynamically - without this, proxy_pass rewrites Host to the upstream and the
    # API would echo a fixed IP. ($host is an nginx var; envsubst's ${LAN_IP}
    # allow-list leaves it untouched.)
    proxy_set_header Host $host;
    location /cloud-init/  { proxy_pass http://${LAN_IP}:{{ .Values.provisionPort }}/cloud-init/; }
    location /heartbeat    { proxy_pass http://${LAN_IP}:{{ .Values.provisionPort }}/heartbeat;  }
    location /clients      { proxy_pass http://${LAN_IP}:{{ .Values.provisionPort }}/clients;    }
    location /onboard.service { proxy_pass http://${LAN_IP}:{{ .Values.provisionPort }}/onboard.service; }
  }
}
{{- end }}
