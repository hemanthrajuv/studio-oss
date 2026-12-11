# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sample data: a demo account and one sample project with a generated placeholder image.

    python -m studio.seed

Idempotent: a second run finds demo@studio.local and changes nothing. The password is
STUDIO_SEED_PASSWORD when set, otherwise generated and printed once (on the run that creates the
account). The image is drawn here in code; no film stills or other media are shipped.
"""
from __future__ import annotations

import hashlib
import io
import os
import secrets
import struct
import uuid
import zlib

from sqlalchemy import select

from studio.auth.passwords import hash_password
from studio.db import app_session, set_company
from studio.db.models import Asset, Project, User
from studio.deps import first_workspace
from studio.media.store import get_store
from studio.tenancy.service import create_workspace

DEMO_EMAIL = "demo@studio.local"
DEMO_NAME = "Demo Maker"
PROJECT_TITLE = "Sample film: The Lighthouse"


def placeholder_png(width: int = 640, height: int = 360) -> bytes:
    """A dusk gradient with a horizon and a sun, as a valid PNG (no image library needed)."""
    rows = []
    sun_x, sun_y, sun_r = width * 0.68, height * 0.58, height * 0.14
    horizon = int(height * 0.62)
    for y in range(height):
        row = bytearray([0])  # filter: none
        t = y / (height - 1)
        for x in range(width):
            if y >= horizon:  # sea
                d = (y - horizon) / (height - horizon)
                r, g, b = int(28 + 20 * d), int(42 + 25 * d), int(66 + 30 * d)
                if abs(x - sun_x) < sun_r * (1 - d) and (y - horizon) % 6 < 2:
                    r, g, b = 214, 150, 96  # reflection
            else:  # sky
                r, g, b = int(46 + 190 * t), int(52 + 90 * t), int(92 + 20 * t)
                if (x - sun_x) ** 2 + (y - sun_y) ** 2 <= sun_r ** 2:
                    r, g, b = 246, 196, 120
            row += bytes((r, g, b))
        rows.append(bytes(row))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))


def seed() -> dict:
    """Create what is missing; return what exists. Safe to run any number of times."""
    created: list[str] = []
    password: str | None = None
    with app_session() as db, db.begin():
        user = db.scalar(select(User).where(User.email == DEMO_EMAIL))
        if user is None:
            password = os.environ.get("STUDIO_SEED_PASSWORD") or secrets.token_urlsafe(12)
            user = User(email=DEMO_EMAIL, name=DEMO_NAME, password_hash=hash_password(password))
            db.add(user)
            db.flush()
            create_workspace(db, user, company_name="Demo studio")
            created.append("account")
        company_id, org_id, _ = first_workspace(db, user.id)
        set_company(db, company_id)

        project = db.scalar(select(Project).where(Project.org_id == org_id, Project.title == PROJECT_TITLE))
        if project is None:
            project = Project(company_id=company_id, org_id=org_id, title=PROJECT_TITLE, kind="film",
                              created_by=user.id)
            db.add(project)
            db.flush()
            created.append("project")

        asset = db.scalar(select(Asset).where(Asset.project_id == project.id, Asset.filename == "placeholder.png"))
        if asset is None:
            data = placeholder_png()
            asset_id = uuid.uuid4()
            key = f"{company_id}/{project.id}/{asset_id}"
            get_store().put_stream(key, io.BytesIO(data), "image/png")
            db.add(Asset(id=asset_id, company_id=company_id, project_id=project.id, key=key,
                         filename="placeholder.png", content_type="image/png", size=len(data),
                         sha256=hashlib.sha256(data).hexdigest(), created_by=user.id))
            created.append("image")
    return {"email": DEMO_EMAIL, "password": password, "project_id": str(project.id), "created": created}


def main() -> None:
    out = seed()
    if out["created"]:
        print(f"Seeded: {', '.join(out['created'])}.")
    else:
        print("Already seeded; nothing changed.")
    print(f"Demo account: {out['email']}")
    if out["password"]:
        print(f"Password: {out['password']}")
    elif "account" not in out["created"]:
        print("Password: unchanged (set when the account was first seeded).")
    print(f"Sample project: {out['project_id']}")


if __name__ == "__main__":
    main()
