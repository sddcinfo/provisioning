# gb10-provision

> **Disclaimer: unofficial and unsupported.** Provided for testing and
> evaluation only, on an "AS IS" basis, with no warranty and no support. Not
> affiliated with or endorsed by Dell. See [DISCLAIMER.md](DISCLAIMER.md).

Wiki: https://sddcinfo.github.io/provisioning/


A self-contained, state-free PXE/onboarding **control plane** for bringing a fresh
NVIDIA GB10 (DGX Spark) appliance online over an isolated provisioning LAN.

It ships as container images + a Helm chart deployed on the appliance's own k3s:

```
containers/
  gb10-dnsmasq/ # DHCP + TFTP/PXE for the isolated provisioning network
  gb10-provision-api/ # FastAPI control-plane: serves cloud-init/autoinstall,
                       # tracks per-client onboarding state, renders user-data
helm/
  gb10-provision/ # Helm chart wiring dnsmasq + nginx + the API together
```

## Design

- **State-free.** No site inventory, credentials, MACs, or operator data live in this
  repo. Everything host-specific is supplied at deploy time via Helm values / env.
- **Isolated-LAN security model.** The API binds only to the provisioning interface
  (`--host $(LAN_IP)`, never `0.0.0.0`) and runs unprivileged. It assumes the
  provisioning network is physically/logically isolated; it is **not** intended to be
  exposed on a routable network.
- **Strict templating.** Jinja rendering uses `StrictUndefined`, so a missing variable
  fails loudly rather than shipping a broken autoinstall seed.

## Deploy

```bash
# Import the images into the appliance's k3s containerd, then:
helm upgrade --install gb10-provision ./helm/gb10-provision \
  --namespace gb10-provision --create-namespace \
  --set lanIface=<provisioning-interface-name> \
  --set lanIp=<provisioning-interface-ip>
```

See `helm/gb10-provision/values.yaml` for the full set of tunables.

## License

MIT - see [LICENSE](LICENSE).
