"""_render_user_data resolves the provisioning server from the request Host
header - never a baked LAN IP - so it stays correct regardless of the server's
current lease.
"""

from __future__ import annotations


def _stage_template(module, body: str) -> None:
    (module.DATA_PATH / "cloud-init-templates" / "user-data.yaml.j2").write_text(body)


def test_provisioning_server_uses_host_header(app_module):
    _stage_template(app_module, "server={{ provisioning_server }} host={{ hostname }}\n")
    out = app_module._render_user_data("aa:bb:cc:dd:ee:ff", host="192.168.50.7")
    assert "server=http://192.168.50.7" in out
    # The baked LAN_IP env must NOT leak in when a Host header is present.
    assert "10.88.0.1" not in out


def test_provisioning_server_falls_back_to_lan_ip_without_host(app_module):
    _stage_template(app_module, "server={{ provisioning_server }}\n")
    out = app_module._render_user_data("aa:bb:cc:dd:ee:ff", host=None)
    assert "server=http://10.88.0.1" in out
