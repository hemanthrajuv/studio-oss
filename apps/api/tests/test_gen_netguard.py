# SPDX-License-Identifier: AGPL-3.0-or-later
"""SSRF guard for provider URLs: each refusal, the operator allowlist, IP pinning, no redirects,
and no upstream bodies in errors."""
import asyncio

import httpx
import pytest
import respx

from studio.generation.providers import netguard
from studio.generation.providers.comfyui import ComfyUIProvider
from studio.generation.providers.comfyui.client import ComfyClient
from studio.generation.providers.contract import Account, ProviderError

PUBLIC = "93.184.216.34"


@pytest.fixture
def dns(monkeypatch):
    table: dict[str, list[str]] = {"comfy.example.com": [PUBLIC]}

    def resolve(host, port):
        try:
            return list(table[host]) if host in table else [str(__import__("ipaddress").ip_address(host))]
        except ValueError:
            raise OSError("no such host") from None

    monkeypatch.setattr(netguard, "resolve", resolve)
    monkeypatch.delenv(netguard.ENV, raising=False)
    return table


@pytest.mark.parametrize("url,code", [
    ("ftp://comfy.example.com", "bad_scheme"),
    ("file:///etc/passwd", "bad_scheme"),
    ("gopher://comfy.example.com:70/", "bad_scheme"),
    ("comfy.example.com:8188", "bad_scheme"),
    ("http://user:pass@comfy.example.com", "credentials_in_url"),
    ("http://", "no_host"),
    ("", "missing"),
    ("http://comfy.example.com:99999", "bad_url"),
    ("http://nowhere.invalid", "unresolvable"),
    ("http://127.0.0.1:8188", "private_address"),
    ("http://localhost.example:8188", "unresolvable"),
    ("http://10.0.0.5", "private_address"),
    ("http://192.168.1.20:8188", "private_address"),
    ("http://172.16.3.4", "private_address"),
    ("http://169.254.169.254/latest/meta-data", "private_address"),
    ("http://100.101.102.103:8188", "private_address"),  # shared/CGNAT space  gitleaks:allow
    ("http://[::1]:8188", "private_address"),
    ("http://[::ffff:127.0.0.1]:8188", "private_address"),
    ("http://[fe80::1]:8188", "private_address"),
    ("http://0.0.0.0:8188", "private_address"),
    ("http://224.0.0.1", "private_address"),
])
def test_refusals(dns, url, code):
    with pytest.raises(netguard.UnsafeURL) as e:
        netguard.vet(url)
    assert e.value.code == code


def test_host_resolving_to_any_private_address_is_refused(dns):
    dns["rebind.example.com"] = [PUBLIC, "127.0.0.1"]
    with pytest.raises(netguard.UnsafeURL, match="private"):
        netguard.vet("http://rebind.example.com")


def test_public_host_is_vetted_and_pinned(dns):
    v = netguard.vet("https://comfy.example.com/base/")
    assert (v.ip, v.port, v.host, v.path) == (PUBLIC, 443, "comfy.example.com", "/base")
    assert v.pinned_base == f"https://{PUBLIC}:443/base" and v.host_header == "comfy.example.com"


def test_allowlisted_host_may_be_private_but_not_metadata(dns, monkeypatch):
    dns["gpu-box.lan"] = ["100.90.1.2"]  # gitleaks:allow
    dns["meta.example"] = ["169.254.169.254"]
    monkeypatch.setenv(netguard.ENV, "gpu-box.lan, meta.example")
    assert netguard.vet("http://gpu-box.lan:8188").ip == "100.90.1.2"  # gitleaks:allow
    with pytest.raises(netguard.UnsafeURL):
        netguard.vet("http://meta.example")


def test_allowlisted_ip_or_range(dns, monkeypatch):
    monkeypatch.setenv(netguard.ENV, "127.0.0.1,10.20.0.0/16")
    assert netguard.vet("http://127.0.0.1:8188").ip == "127.0.0.1"
    assert netguard.vet("http://10.20.5.5").ip == "10.20.5.5"
    with pytest.raises(netguard.UnsafeURL):
        netguard.vet("http://10.21.0.1")


def test_client_vets_on_construction(dns):
    with pytest.raises(ProviderError, match="not allowed"):
        ComfyClient("http://169.254.169.254")
    with pytest.raises(ProviderError, match="not allowed"):
        ComfyClient("file:///etc/passwd")


def test_provider_calls_refuse_an_unsafe_saved_url(dns):
    """A URL saved before the guard existed (or edited in the database) is still refused at call time."""
    p = ComfyUIProvider(recent_gpu_seconds=lambda c, m: [])
    result = asyncio.run(p.test(Account(provider_id="comfyui", config={"base_url": "http://127.0.0.1:8188"})))
    assert result.ok is False and "not allowed" in result.message
    assert p.validate_config({"base_url": "https://comfy.example.com/"})["base_url"] == "https://comfy.example.com"
    with pytest.raises(netguard.UnsafeURL):
        p.validate_config({"base_url": "http://10.0.0.1:8188"})


@respx.mock(assert_all_called=False)
def test_connection_goes_to_the_pinned_ip_with_the_host_name(dns, respx_mock):
    route = respx_mock.get(f"http://{PUBLIC}:8188/system_stats").respond(json={"devices": []})

    async def go():
        async with ComfyClient("http://comfy.example.com:8188") as c:
            return await c.system_stats()
    assert asyncio.run(go()) == {"devices": []}
    req = route.calls.last.request
    assert req.headers["host"] == "comfy.example.com:8188"
    assert req.url.host == PUBLIC


@respx.mock(assert_all_called=False)
def test_redirects_are_not_followed(dns, respx_mock):
    respx_mock.get(f"http://{PUBLIC}:8188/system_stats").respond(
        302, headers={"Location": "http://169.254.169.254/latest/meta-data"})
    inner = respx_mock.get("http://169.254.169.254/latest/meta-data").respond(text="secret-role")

    async def go():
        async with ComfyClient("http://comfy.example.com:8188") as c:
            return await c.system_stats()
    with pytest.raises(ProviderError, match="redirect") as e:
        asyncio.run(go())
    assert not inner.called and "169.254" not in str(e.value)


@respx.mock(assert_all_called=False)
def test_upstream_bodies_stay_out_of_errors(dns, respx_mock, caplog):
    body = "<html>internal admin panel: token=abc123</html>"
    respx_mock.get(f"http://{PUBLIC}:8188/system_stats").respond(500, text=body)

    async def go():
        async with ComfyClient("http://comfy.example.com:8188") as c:
            return await c.system_stats()
    with pytest.raises(ProviderError) as e:
        asyncio.run(go())
    assert "abc123" not in str(e.value) and "HTTP 500" in str(e.value)
    assert "abc123" in caplog.text  # kept for the operator, server-side


def test_transport_errors_are_generic(dns, monkeypatch):
    monkeypatch.setenv(netguard.ENV, "127.0.0.1")

    async def go():
        async with ComfyClient("http://127.0.0.1:9", timeout=1.0) as c:
            await c.system_stats()
    with pytest.raises(ProviderError) as e:
        asyncio.run(go())
    assert str(e.value) == ("Cannot reach ComfyUI at http://127.0.0.1:9: the connection was refused or the "
                            "host is unreachable.")
    assert e.value.charged is False


def test_save_refuses_unsafe_urls(person, dns):
    for url, code in [("http://169.254.169.254", "private_address"), ("ftp://comfy.example.com", "bad_scheme"),
                      ("http://127.0.0.1:8188", "private_address")]:
        r = person.client.put("/api/providers/comfyui/account", json={"config": {"base_url": url}})
        assert r.status_code == 422, r.text
        assert r.json()["detail"]["code"] == code
    ok = person.client.put("/api/providers/comfyui/account", json={"config": {"base_url": "https://comfy.example.com/"}})
    assert ok.status_code == 200 and ok.json()["account"]["config"]["base_url"] == "https://comfy.example.com"
    assert httpx  # imported for respx
