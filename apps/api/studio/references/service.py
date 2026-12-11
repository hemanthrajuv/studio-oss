# SPDX-License-Identifier: AGPL-3.0-or-later
"""References: research runs for a character, location or prop, the pictures they propose, pictures
people add by hand (upload, paste, link), keep/skip review, links to assets and shots, and the moodboard
(references with no asset link).

Every picture the server downloads goes through `studio.net.safe_fetch`; research pictures must also be
on the research site list (`studio.references.config`).
"""
from __future__ import annotations

import datetime as dt
import functools
import hashlib
import logging
import uuid
from urllib.parse import urlsplit

from fastapi import status
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DB

from studio.db.models import Asset, Project
from studio.jobs import queue
from studio.media.store import get_store
from studio.net import safe_fetch
from studio.preproduction.models import LibraryAsset, ProjectAsset, Shot
from studio.projects.errors import ApiError
from studio.references.models import Reference, ReferenceLink, ResearchRun

log = logging.getLogger(__name__)

JOB = "references.research"
KINDS = ("character", "location", "prop")
STATUSES = ("proposed", "kept", "skipped")
MAX_PICTURES = 8
MAX_FACTS = 5

# The download used for research pictures and "add by link": the `reference-image` egress profile
# (agent-security 4.1; tests swap in a resolver and dialer).
fetch = functools.partial(safe_fetch.fetch, profile="reference-image")


def _err(code: int, error: str, detail: str) -> ApiError:
    return ApiError(code, error, detail)


def web_url(url: str | None) -> str | None:
    """An http(s) link worth showing, or None."""
    url = (url or "").strip()
    return url[:2000] if urlsplit(url).scheme in ("http", "https") and urlsplit(url).hostname else None


# ---------------------------------------------------------------- assets of a project

def project_asset_ids(db: DB, project_id: uuid.UUID) -> set[uuid.UUID]:
    used = set(db.scalars(select(ProjectAsset.asset_id).where(ProjectAsset.project_id == project_id)))
    own = set(db.scalars(select(LibraryAsset.id).where(LibraryAsset.project_id == project_id)))
    return used | own


def load_asset(db: DB, project: Project, asset_id: uuid.UUID) -> LibraryAsset:
    a = db.get(LibraryAsset, asset_id)
    if a is None or a.id not in project_asset_ids(db, project.id):
        raise _err(status.HTTP_404_NOT_FOUND, "not_found", "No such character, location or prop in this project.")
    return a


def asset_title(a: LibraryAsset) -> str:
    return a.name + (f" ({a.state})" if getattr(a, "state", None) else "")


# ---------------------------------------------------------------- research runs

def _clear_stale(db: DB, asset_id: uuid.UUID) -> None:
    """A run whose job has ended without finishing it (worker died) no longer blocks the asset."""
    db.execute(text(
        "UPDATE research_runs r SET state = 'failed', error = coalesce(r.error, 'the job ended'), "
        "finished_at = clock_timestamp() FROM jobs j WHERE r.asset_id = :a AND r.job_id = j.id "
        "AND r.state IN ('queued', 'running') AND j.state IN ('succeeded', 'failed', 'cancelled')"),
        {"a": asset_id})


def start(db: DB, project: Project, asset: LibraryAsset, steer: str, by: uuid.UUID | None) -> ResearchRun | None:
    """Queue research for an asset; None when its research is already queued or running."""
    if asset.kind not in KINDS:
        raise _err(422, "invalid", "Only characters, locations and props are researched.")
    _clear_stale(db, asset.id)
    sp = db.begin_nested()
    try:
        run = ResearchRun(company_id=project.company_id, project_id=project.id, asset_id=asset.id,
                          steer=(steer or "").strip()[:2000], state="queued", created_by=by)
        db.add(run)
        db.flush()
        sp.commit()
    except IntegrityError:
        sp.rollback()
        return None
    job = queue.enqueue(db, project.company_id, JOB, {"run_id": str(run.id), "asset_id": str(asset.id)},
                        project_id=project.id, created_by=by)
    run.job_id = job.id
    db.flush()
    return run


def runs(db: DB, project_id: uuid.UUID, asset_id: uuid.UUID | None = None) -> list[ResearchRun]:
    q = select(ResearchRun).where(ResearchRun.project_id == project_id)
    if asset_id is not None:
        q = q.where(ResearchRun.asset_id == asset_id)
    return list(db.scalars(q.order_by(ResearchRun.created_at.desc())))


def finish(db: DB, run: ResearchRun, state: str, *, proposed: int = 0, refused: list | None = None,
           error: str | None = None) -> None:
    db.execute(update(ResearchRun).where(ResearchRun.id == run.id).values(
        state=state, proposed=proposed, refused=refused or [], error=error, finished_at=text("clock_timestamp()")))


# ---------------------------------------------------------------- pictures

def save_image(db: DB, project: Project, data: bytes, content_type: str, filename: str,
               by: uuid.UUID | None) -> Asset:
    """Store downloaded picture bytes as project media."""
    asset_id = uuid.uuid4()
    key = f"{project.company_id}/{project.id}/{asset_id}"
    store = get_store()
    store.put(key, data, content_type)
    try:
        m = Asset(id=asset_id, company_id=project.company_id, project_id=project.id, key=key,
                  filename=(filename or "reference")[:255], content_type=content_type, size=len(data),
                  sha256=hashlib.sha256(data).hexdigest(), created_by=by)
        db.add(m)
        db.flush()
    except Exception:
        store.delete(key)
        raise
    return m


def filename_of(url: str, content_type: str) -> str:
    name = (urlsplit(url).path.rsplit("/", 1)[-1] or "reference")[:120]
    ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp"}.get(content_type, "")
    return name if "." in name else name + ext


def add_reference(db: DB, project: Project, *, media_id: uuid.UUID, origin: str, status_: str,
                  by: uuid.UUID | None, asset_id: uuid.UUID | None = None, title: str = "", take: str = "",
                  note: str = "", tags: list[str] | None = None, source_page_url: str | None = None,
                  image_url: str | None = None, run_id: uuid.UUID | None = None) -> Reference:
    ref = Reference(company_id=project.company_id, project_id=project.id, media_id=media_id, status=status_,
                    origin=origin, source_page_url=web_url(source_page_url), image_url=web_url(image_url),
                    title=(title or "")[:300], take=(take or "")[:1000], note=(note or "")[:2000],
                    tags=clean_tags(tags or []), research_run_id=run_id, created_by=by)
    db.add(ref)
    db.flush()
    if asset_id is not None:
        link(db, ref, "asset", asset_id, by)
    return ref


def clean_tags(tags: list[str]) -> list[str]:
    out: list[str] = []
    for t in tags:
        t = " ".join(str(t).split()).lower()[:40]
        if t and t not in out:
            out.append(t)
    return out[:20]


def link(db: DB, ref: Reference, kind: str, target_id: uuid.UUID, by: uuid.UUID | None) -> bool:
    """Link a reference to an asset or a shot; False when it was already linked."""
    if db.get(ReferenceLink, (ref.id, kind, target_id)) is not None:
        return False
    db.add(ReferenceLink(reference_id=ref.id, target_kind=kind, target_id=target_id,
                         company_id=ref.company_id, created_by=by))
    db.flush()
    return True


def unlink(db: DB, ref: Reference, kind: str, target_id: uuid.UUID) -> bool:
    row = db.get(ReferenceLink, (ref.id, kind, target_id))
    if row is None:
        return False
    db.delete(row)
    db.flush()
    return True


def check_target(db: DB, project: Project, kind: str, target_id: uuid.UUID) -> str:
    """The display name of a link target in this project; 404 otherwise."""
    if kind == "asset":
        return asset_title(load_asset(db, project, target_id))
    shot = db.get(Shot, target_id)
    if shot is None or shot.project_id != project.id:
        raise _err(status.HTTP_404_NOT_FOUND, "not_found", "No such shot in this project.")
    return f"shot {shot.code}"


def media_for(db: DB, project: Project, media_id: uuid.UUID) -> Asset:
    """An uploaded or pasted picture: project media that is an image."""
    m = db.get(Asset, media_id)
    if m is None or m.project_id != project.id:
        raise _err(status.HTTP_404_NOT_FOUND, "not_found", "No such picture in this project.")
    if not (m.content_type or "").startswith("image/"):
        raise _err(422, "not_image", "That file is not a picture.")
    return m


def fetch_link(db: DB, project: Project, url: str, by: uuid.UUID | None) -> Asset:
    """Download an image link under the safe-fetch rules and store it."""
    if web_url(url) is None:
        raise _err(422, "invalid", "Give an http or https link to a picture.")
    try:
        res = fetch(url)
    except safe_fetch.FetchRefused as e:
        log.info("reference link refused (%s): %s", e.reason, e)
        raise _err(422, f"fetch_{e.reason}", f"That link was not fetched: {e.public}.") from None
    return save_image(db, project, res.content, res.content_type, filename_of(url, res.content_type), by)


def links_of(db: DB, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[ReferenceLink]]:
    out: dict[uuid.UUID, list[ReferenceLink]] = {i: [] for i in ids}
    if ids:
        for row in db.scalars(select(ReferenceLink).where(ReferenceLink.reference_id.in_(ids))
                              .order_by(ReferenceLink.created_at)):
            out[row.reference_id].append(row)
    return out


def touch(ref: Reference) -> None:
    ref.updated_at = dt.datetime.now(dt.UTC)


def research_prompt(db: DB, project: Project, asset: LibraryAsset, steer: str):
    """The research prompt for an asset (used by the job and by its quote)."""
    from studio.preproduction import library
    from studio.references import briefs, config
    from studio.writing.service import film
    _, card_v = library.card_of(db, asset)
    return briefs.research(film(db, project), asset.kind, asset_title(asset), card_v.body if card_v else "",
                           steer or "", config.research_domains())
