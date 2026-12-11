# SPDX-License-Identifier: AGPL-3.0-or-later
"""Upload, signed URLs and serving (specs/media-storage)."""
import hashlib
import time

import pytest

from studio.config import get_settings
from studio.media import signing, sniff

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 40
EXE = b"MZ\x90\x00" + b"\x00" * 60


def upload(person, project_id, name, data, ctype="application/octet-stream"):
    return person.client.post(f"/api/projects/{project_id}/assets", files={"file": (name, data, ctype)})


def test_upload_png_is_stored_and_listed(person):
    p = person.project()
    r = upload(person, p["id"], "frame.png", PNG, "image/png")
    assert r.status_code == 201, r.text
    a = r.json()
    assert (a["content_type"], a["size"], a["filename"]) == ("image/png", len(PNG), "frame.png")
    assert a["sha256"] == hashlib.sha256(PNG).hexdigest()
    listed = person.client.get(f"/api/projects/{p['id']}/assets").json()
    assert [x["id"] for x in listed] == [a["id"]]


def test_signed_url_serves_the_file(person):
    p = person.project()
    a = upload(person, p["id"], "frame.png", PNG).json()
    u = person.client.get(f"/api/assets/{a['id']}/url").json()
    assert u["url"].startswith("/api/media/")
    r = person.client.get(u["url"])
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_media_url_needs_no_session(person):
    from conftest import Person
    a = upload(person, person.project()["id"], "frame.png", PNG).json()
    url = person.client.get(f"/api/assets/{a['id']}/url").json()["url"]
    assert Person().client.get(url).status_code == 200  # holding the link is enough


@pytest.mark.parametrize("name,data", [
    ("tool.exe", EXE),
    ("tool.png", EXE),               # executable bytes behind an image name
    ("photo.png", b"<!DOCTYPE html><html><script>alert(1)</script></html>"),
    ("photo.png", b"just some text"),  # text named as an image
    ("page.html", b"hello"),
    ("drawing.svg", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"),
    ("data.json", b"{not json"),
])
def test_disallowed_files_are_refused_and_not_stored(person, name, data):
    p = person.project()
    r = upload(person, p["id"], name, data, "image/png")
    assert r.status_code == 415, (name, r.text)
    assert person.client.get(f"/api/projects/{p['id']}/assets").json() == []


def test_oversize_is_refused(person, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_upload_bytes", 1000)
    p = person.project()
    r = upload(person, p["id"], "big.png", PNG + b"\x00" * 2000)
    assert r.status_code == 413
    assert person.client.get(f"/api/projects/{p['id']}/assets").json() == []


def test_declared_oversize_body_is_refused_before_reading(person):
    from studio.main import create_app
    from fastapi.testclient import TestClient
    s = get_settings()
    old = s.max_upload_bytes
    s.max_upload_bytes = 10
    try:
        client = TestClient(create_app(), cookies=person.client.cookies)
        r = client.post("/api/projects/x/assets", content=b"x" * (2 << 20),
                        headers={"X-CSRF-Token": person.me["csrf_token"]})
    finally:
        s.max_upload_bytes = old
    assert r.status_code == 413


def test_allowed_text_and_json(person):
    p = person.project()
    assert upload(person, p["id"], "notes.md", "# Scene 1\nINT. HOUSE".encode()).json()["content_type"] == "text/plain"
    assert upload(person, p["id"], "beat.json", b'{"a": 1}').json()["content_type"] == "application/json"


def token_of(url):
    return url.removeprefix("/api/media/")


def test_expired_link_is_403(person):
    a = upload(person, person.project()["id"], "frame.png", PNG).json()
    url, _ = signing.sign(a["id"], now=time.time() - 7200)
    assert person.client.get(url).status_code == 403


@pytest.mark.parametrize("part", [0, 1, 2])
def test_altered_link_is_403(person, other, part):
    a = upload(person, person.project()["id"], "frame.png", PNG).json()
    url = person.client.get(f"/api/assets/{a['id']}/url").json()["url"]
    pieces = token_of(url).split(".")
    if part == 0:  # point the signature at another asset
        b = upload(other, other.project()["id"], "x.png", PNG).json()
        pieces[0] = b["id"]
    elif part == 1:  # extend the expiry
        pieces[1] = str(int(pieces[1]) + 3600)
    else:
        pieces[2] = pieces[2][:-2] + ("AA" if not pieces[2].endswith("AA") else "BB")
    assert person.client.get("/api/media/" + ".".join(pieces)).status_code == 403


def test_link_lifetime_is_at_most_an_hour():
    _, expires = signing.sign("00000000-0000-0000-0000-000000000000", seconds=99999)
    assert expires - time.time() <= 3601


def test_non_member_gets_404(person, other):
    p = person.project()
    a = upload(person, p["id"], "frame.png", PNG).json()
    assert other.client.get(f"/api/assets/{a['id']}/url").status_code == 404
    assert other.client.get(f"/api/projects/{p['id']}/assets").status_code == 404
    assert upload(other, p["id"], "frame.png", PNG).status_code == 404


def test_s3_backend_redirects_to_presigned_url(person, monkeypatch):
    import studio.media.routes as routes
    a = upload(person, person.project()["id"], "frame.png", PNG).json()
    url = person.client.get(f"/api/assets/{a['id']}/url").json()["url"]

    class FakeS3:
        def local_path(self, key):
            return None

        def url(self, key, expires=3600):
            assert 0 < expires <= 3600
            return f"https://bucket.example/{key}?sig=1"

    monkeypatch.setattr(routes, "get_store", lambda: FakeS3())
    monkeypatch.setattr(get_settings(), "objects_backend", "s3")
    r = person.client.get(url, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("https://bucket.example/")


@pytest.mark.parametrize("data,kind", [
    (PNG, "image/png"), (b"\xff\xd8\xff\xe0", "image/jpeg"), (b"RIFF\0\0\0\0WEBPVP8 ", "image/webp"),
    (b"GIF89a", "image/gif"), (b"\0\0\0\x18ftypmp42", "video/mp4"), (b"\0\0\0\x14ftypqt  ", "video/quicktime"),
    (b"\x1a\x45\xdf\xa3", "video/webm"), (b"RIFF\0\0\0\0WAVEfmt ", "audio/wav"), (b"ID3\x04", "audio/mpeg"),
    (b"fLaC", "audio/flac"), (b"%PDF-1.7", "application/pdf"), ("héllo".encode(), "text/plain"),
    (EXE, None), (b"\x7fELF\x02", None),
])
def test_sniff(data, kind):
    assert sniff.sniff(data, complete=True) == kind
