# SPDX-License-Identifier: AGPL-3.0-or-later
"""7.1: the safe fetch module against a local test server.

The test server listens on loopback, which the fetcher refuses. For the cases that must reach it,
a test resolver maps the made-up host `pictures.example` to a public address (93.184.216.34) and a
test `dial` connects that checked address to the local server, so the address check itself is the
real one."""
import http.server
import threading

import pytest

from studio.net.safe_fetch import FetchRefused, fetch_image

PUBLIC = "93.184.216.34"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
BIG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 5000


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, body=b"", headers=()):
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        if body is not None:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        port = self.server.server_address[1]
        routes = {
            "/pic.png": lambda: self._send(200, PNG, [("Content-Type", "image/png")]),
            "/page.html": lambda: self._send(200, b"<html><body>hi</body></html>", [("Content-Type", "image/png")]),
            "/big.png": lambda: self._send(200, BIG),
            "/big-unsized.png": lambda: self._chunked(BIG),
            "/to-pic": lambda: self._send(302, b"", [("Location", "/pic.png")]),
            "/to-loopback": lambda: self._send(302, b"", [("Location", f"http://127.0.0.1:{port}/pic.png")]),
            "/to-private": lambda: self._send(302, b"", [("Location", "http://10.0.0.1/pic.png")]),
            "/to-metadata": lambda: self._send(301, b"", [("Location", "http://169.254.169.254/latest/meta-data")]),
            "/loop": lambda: self._send(302, b"", [("Location", "/loop")]),
            "/missing": lambda: self._send(404, b"no"),
        }
        routes.get(self.path, routes["/missing"])()

    def _chunked(self, body):
        self.send_response(200)
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True


@pytest.fixture(scope="module")
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_address[1]
    srv.shutdown()


def resolver(host, port):
    return {"pictures.example": [PUBLIC], "inside.example": ["10.1.2.3"],
            "mixed.example": [PUBLIC, "127.0.0.1"]}[host]


def fetch(url, **kw):
    dial = lambda ip, port: ("127.0.0.1", port) if ip == PUBLIC else (ip, port)  # noqa: E731
    return fetch_image(url, resolver=resolver, dial=dial, **kw)


def refused(url, reason, **kw):
    with pytest.raises(FetchRefused) as e:
        fetch(url, **kw)
    assert e.value.reason == reason, str(e.value)
    return e.value


def test_allowed_image(server):
    r = fetch(f"http://pictures.example:{server}/pic.png")
    assert r.content == PNG and r.content_type == "image/png" and r.redirects == ()


def test_redirect_within_public_host_is_followed(server):
    r = fetch(f"http://pictures.example:{server}/to-pic")
    assert r.content == PNG and r.url.endswith("/pic.png") and len(r.redirects) == 1


@pytest.mark.parametrize("url", ["http://127.0.0.1:{port}/pic.png", "http://localhost:{port}/pic.png",
                                 "http://10.0.0.1/pic.png", "http://169.254.169.254/latest/meta-data",
                                 "http://[::1]:{port}/pic.png", "http://[::ffff:127.0.0.1]:{port}/pic.png",
                                 "http://192.168.0.10/x.png", "http://0.0.0.0:{port}/pic.png"])
def test_private_and_local_addresses_are_refused(server, url):
    with pytest.raises(FetchRefused) as e:
        fetch_image(url.format(port=server))  # the real resolver
    assert e.value.reason == "private_address"


def test_host_resolving_to_private_address_is_refused(server):
    refused(f"http://inside.example:{server}/pic.png", "private_address")
    refused(f"http://mixed.example:{server}/pic.png", "private_address")


@pytest.mark.parametrize("path", ["/to-loopback", "/to-private", "/to-metadata"])
def test_redirect_to_private_is_refused(server, path):
    e = refused(f"http://pictures.example:{server}{path}", "private_address")
    assert "pictures.example" not in e.url


def test_too_many_redirects(server):
    refused(f"http://pictures.example:{server}/loop", "redirects")


def test_oversize_by_header_and_by_body(server):
    refused(f"http://pictures.example:{server}/big.png", "too_large", max_bytes=1000)
    refused(f"http://pictures.example:{server}/big-unsized.png", "too_large", max_bytes=1000)
    assert fetch(f"http://pictures.example:{server}/big.png", max_bytes=10_000).size == len(BIG)


def test_not_an_image(server):
    refused(f"http://pictures.example:{server}/page.html", "not_image")


def test_http_error_and_schemes(server):
    refused(f"http://pictures.example:{server}/missing", "http_status")
    refused("ftp://pictures.example/pic.png", "scheme")
    refused("file:///etc/passwd", "scheme")
    refused(f"http://user:pw@pictures.example:{server}/pic.png", "credentials")


def test_allowed_url_is_checked_on_every_redirect(server):
    listed = lambda u: "pictures.example" in u  # noqa: E731
    assert fetch(f"http://pictures.example:{server}/to-pic", allowed_url=listed).content == PNG
    e = refused(f"http://pictures.example:{server}/to-loopback", "not_listed",
                allowed_url=lambda u: u.startswith("http://pictures.example"))
    assert e.public == "the site is not on the allowed list"
    refused(f"http://pictures.example:{server}/pic.png", "not_listed", allowed_url=lambda u: False)


def test_public_messages_do_not_name_addresses(server):
    e = refused("http://inside.example/pic.png", "private_address")
    assert "10.1.2.3" in str(e) and "10.1.2.3" not in e.public and "inside.example" not in e.public
