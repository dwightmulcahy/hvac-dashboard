"""Kiosk footer icons: storage, validation, roles, and that every offered view has a value."""

import sys

import pytest


@pytest.fixture
def host(api_module):
    return sys.modules["plugin_host"]


def _headers(role):
    return {"Authorization": f"Bearer {sys.modules['auth']._create_token('u', role)}"}


def _set(client, headers, *ids):
    return client.post("/plugins/footer-icons", json={"ids": list(ids)}, headers=headers)


def test_order_is_kept_and_survives_a_reload(host, client, auth_headers):
    assert client.get("/plugins", headers=auth_headers).json()["footer"] == []
    assert _set(client, auth_headers, "uv", "tides", "uv").json() == {"footer": ["uv", "tides"]}
    assert client.get("/plugins", headers=auth_headers).json()["footer"] == ["uv", "tides"]
    assert host._load_config()[host.FOOTER_KEY] == ["uv", "tides"]
    assert _set(client, auth_headers).json() == {"footer": []}


@pytest.mark.parametrize("ids", [["nope"], ["weather"], ["uv", "btc", "tides", "stocks", "energy"]])
def test_rejects(client, auth_headers, ids):
    assert _set(client, auth_headers, *ids).status_code == 422


def test_operators_may_set_it_viewers_may_not(client, api_module):
    assert _set(client, _headers("viewer"), "uv").status_code == 403
    assert _set(client, _headers("operator"), "uv").status_code == 200
    # still admin only: a plugin's own settings
    assert client.put("/plugins/uv", json={"enabled": True}, headers=_headers("operator")).status_code == 403


def test_a_removed_plugin_is_dropped(host):
    host._config[host.FOOTER_KEY] = ["gone", "weather", "uv"]
    assert host.footer_icons() == ["uv"]


def test_footer_flag_matches_the_view(host):
    for pid, p in host.PLUGINS.items():
        view = (host.PLUGINS_DIR / pid / "view.js").read_text(encoding="utf-8")
        assert ("{ render, brief }" in view) == bool(p.manifest.get("footer")), pid
