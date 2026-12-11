# SPDX-License-Identifier: AGPL-3.0-or-later
"""Client review (client-review): deliverables sent to a client by an expiring, revocable link; the client
comments and decides without an account; rounds are counted per deliverable.

Team routes (review.clients.manage; 404 when the workspace is not in team mode):
GET  /projects/{id}/deliverables              list with current round, decision and links
POST /projects/{id}/deliverables              title + ordered items; opens round 1
GET  /deliverables/{id}                       every round with its items, decision and client comments
POST /deliverables/{id}/rounds                send a changed set of versions: closes the current round, opens the next
POST /deliverables/{id}/links                 a link (the token is shown once; only its sha256 is stored)
DELETE /client-links/{id}                     revoke

Link routes (no account; the `studio_review` cookie names a link session bound to one link):
POST /review-links/{token}/session            name -> session cookie, plus the session's CSRF token
GET  /review-link/round                       the current round's items, client comments and decision
POST /review-link/comments                    comment on an item of the current round (X-CSRF-Token)
POST /review-link/decision                    approve or request changes, once per round (X-CSRF-Token)

A link is resolved before its company is known through `client_link_by_token_hash()` and a session through
`client_link_session_by_hash()` (SECURITY DEFINER, migration 0008_1); hashes are compared again in constant
time. Expiry, revocation and team mode are checked on every link request. Link responses use their own
models below, which carry no lineage, prompts, seeds, models, costs or internal comments.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import secrets
import types
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session as DB

from studio.config import get_settings
from studio.db import set_company
from studio.db.models import Project
from studio.deps import Auth, DBDep, load_project, not_found, require
from studio.media import signing
from studio.projects import activity
from studio.projects.errors import ApiError
from studio.review import comments, perms, subjects
from studio.review.models import Comment, Deliverable, Link, LinkSession, Round

router = APIRouter(tags=["review"])
link_router = APIRouter(tags=["review-link"])

COOKIE = "studio_review"
COOKIE_PATH = "/api/review-link"
DEFAULT_DAYS = 14
MAX_DAYS = 90
MAX_ITEMS = 200
SESSION_DAYS = 30

ClientsManage = Annotated[Auth, Depends(require(perms.CLIENTS_MANAGE))]
ItemClients = Annotated[Auth, Depends(require(perms.CLIENTS_MANAGE, project_param=None, project_from_item=True))]


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _team(db: DB, project: Project) -> None:
    from studio.people.team import team_mode
    if not team_mode(db, project.org_id):
        raise not_found("Not found.")


# --- team shapes -------------------------------------------------------------------------------------

class ItemRef(BaseModel):
    kind: str
    id: uuid.UUID


class DeliverableIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    items: list[ItemRef] = Field(min_length=1, max_length=MAX_ITEMS)


class RoundIn(BaseModel):
    items: list[ItemRef] = Field(min_length=1, max_length=MAX_ITEMS)


class LinkIn(BaseModel):
    expires_in_days: int = Field(DEFAULT_DAYS, ge=1, le=MAX_DAYS)


class LinkOut(BaseModel):
    id: uuid.UUID
    expires_at: dt.datetime
    revoked_at: dt.datetime | None
    created_at: dt.datetime
    valid: bool


class NewLinkOut(LinkOut):
    token: str
    url: str


class RoundOut(BaseModel):
    id: uuid.UUID
    number: int
    items: list[dict[str, Any]]
    sent_at: dt.datetime
    closed_at: dt.datetime | None
    decision: str | None
    decided_by_name: str | None
    decided_at: dt.datetime | None
    client_comments: int


class DeliverableOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    current_round: RoundOut | None
    rounds: list[RoundOut]
    links: list[LinkOut]
    status: str
    created_at: dt.datetime


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def link_out(link: Link) -> LinkOut:
    return LinkOut(id=link.id, expires_at=link.expires_at, revoked_at=link.revoked_at, created_at=link.created_at,
                   valid=link.revoked_at is None and link.expires_at > _now())


def _labels(db: DB, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for i in items:
        s = subjects.load(db, i["kind"], uuid.UUID(i["id"]))
        out.append({"kind": i["kind"], "id": i["id"], "label": s.label if s else "(removed)"})
    return out


def round_out(db: DB, r: Round) -> RoundOut:
    n = db.scalar(select(func.count()).select_from(Comment).where(Comment.client_round_id == r.id)) or 0
    return RoundOut(id=r.id, number=r.number, items=_labels(db, r.items or []), sent_at=r.sent_at,
                    closed_at=r.closed_at, decision=r.decision, decided_by_name=r.decided_by_name,
                    decided_at=r.decided_at, client_comments=n)


def _status(r: Round | None) -> str:
    if r is None:
        return "draft"
    if r.decision == "approved":
        return f"approved, round {r.number}"
    if r.decision == "changes":
        return f"changes requested, round {r.number}"
    return f"waiting, round {r.number}"


def deliverable_out(db: DB, d: Deliverable) -> DeliverableOut:
    rounds = list(db.scalars(select(Round).where(Round.deliverable_id == d.id).order_by(Round.number.desc())))
    links = list(db.scalars(select(Link).where(Link.deliverable_id == d.id).order_by(Link.created_at.desc())))
    cur = next((r for r in rounds if r.id == d.current_round_id), None)
    return DeliverableOut(id=d.id, project_id=d.project_id, title=d.title,
                          current_round=round_out(db, cur) if cur else None,
                          rounds=[round_out(db, r) for r in rounds], links=[link_out(x) for x in links],
                          status=_status(cur), created_at=d.created_at)


def _items(db: DB, auth: Auth, project: Project, refs: list[ItemRef]) -> list[dict[str, str]]:
    seen, out = set(), []
    for ref in refs:
        s = subjects.get(db, auth, ref.kind, ref.id)
        if s.project_id != project.id:
            raise not_found("No such output.")
        if s.state != "ready" or s.media_id is None:
            raise ApiError(status.HTTP_400_BAD_REQUEST, "not_ready", f"{s.label} is not finished yet.")
        key = (s.kind, s.id)
        if key not in seen:
            seen.add(key)
            out.append({"kind": s.kind, "id": str(s.id)})
    load_project(db, auth, project.id)  # back to the project's role after the per-item checks
    return out


def _deliverable(db: DB, auth: Auth, deliverable_id: uuid.UUID) -> tuple[Deliverable, Project]:
    d = db.get(Deliverable, deliverable_id)
    if d is None:
        raise not_found("No such deliverable.")
    project = load_project(db, auth, d.project_id)
    _team(db, project)
    return d, project


def _open_round(db: DB, auth: Auth, d: Deliverable, items: list[dict[str, str]]) -> Round:
    last = db.scalar(select(func.max(Round.number)).where(Round.deliverable_id == d.id)) or 0
    if d.current_round_id is not None:
        cur = db.get(Round, d.current_round_id)
        if cur is not None and cur.closed_at is None:
            cur.closed_at = _now()
    r = Round(company_id=d.company_id, project_id=d.project_id, deliverable_id=d.id, number=last + 1, items=items,
              sent_by=auth.user_id)
    db.add(r)
    db.flush()
    d.current_round_id = r.id
    db.flush()
    return r


# --- team routes -------------------------------------------------------------------------------------

@router.get("/projects/{project_id}/deliverables")
def list_deliverables(project_id: uuid.UUID, auth: ClientsManage, db: DBDep) -> list[DeliverableOut]:
    project = load_project(db, auth, project_id)
    _team(db, project)
    rows = db.scalars(select(Deliverable).where(Deliverable.project_id == project.id)
                      .order_by(Deliverable.created_at.desc()))
    return [deliverable_out(db, d) for d in rows]


@router.post("/projects/{project_id}/deliverables", status_code=201)
@activity.logged
def create_deliverable(project_id: uuid.UUID, body: DeliverableIn, auth: ClientsManage, db: DBDep) -> DeliverableOut:
    project = load_project(db, auth, project_id)
    _team(db, project)
    items = _items(db, auth, project, body.items)
    d = Deliverable(company_id=project.company_id, project_id=project.id, title=body.title.strip(),
                    created_by=auth.user_id)
    db.add(d)
    db.flush()
    _open_round(db, auth, d, items)
    activity.record(db, auth, project.id, "created", "deliverable", d.id,
                    f"{auth.user.name} made the deliverable “{d.title}” with {len(items)} "
                    f"item{'s' if len(items) != 1 else ''}", {"round": 1})
    return deliverable_out(db, d)


@router.get("/deliverables/{deliverable_id}")
def get_deliverable(deliverable_id: uuid.UUID, auth: ItemClients, db: DBDep) -> DeliverableOut:
    d, _ = _deliverable(db, auth, deliverable_id)
    return deliverable_out(db, d)


@router.post("/deliverables/{deliverable_id}/rounds", status_code=201)
@activity.logged
def send_round(deliverable_id: uuid.UUID, body: RoundIn, auth: ItemClients, db: DBDep) -> DeliverableOut:
    d, project = _deliverable(db, auth, deliverable_id)
    items = _items(db, auth, project, body.items)
    r = _open_round(db, auth, d, items)
    activity.record(db, auth, project.id, "sent", "deliverable", d.id,
                    f"{auth.user.name} sent round {r.number} of “{d.title}”", {"round": r.number})
    return deliverable_out(db, d)


@router.post("/deliverables/{deliverable_id}/links", status_code=201)
@activity.logged
def create_link(deliverable_id: uuid.UUID, body: LinkIn, auth: ItemClients, db: DBDep) -> NewLinkOut:
    d, project = _deliverable(db, auth, deliverable_id)
    token = secrets.token_urlsafe(32)
    link = Link(company_id=d.company_id, project_id=d.project_id, deliverable_id=d.id, token_hash=_hash(token),
                expires_at=_now() + dt.timedelta(days=body.expires_in_days), created_by=auth.user_id)
    db.add(link)
    db.flush()
    db.refresh(link)
    activity.record(db, auth, project.id, "linked", "deliverable", d.id,
                    f"{auth.user.name} made a review link for “{d.title}”, valid {body.expires_in_days} days",
                    {"link_id": str(link.id), "expires_at": link.expires_at.isoformat()})
    return NewLinkOut(**link_out(link).model_dump(), token=token, url=f"/r/{token}")


@router.delete("/client-links/{link_id}")
@activity.logged
def revoke_link(link_id: uuid.UUID, auth: ItemClients, db: DBDep) -> LinkOut:
    link = db.get(Link, link_id)
    if link is None:
        raise not_found("No such link.")
    d, project = _deliverable(db, auth, link.deliverable_id)
    if link.revoked_at is None:
        link.revoked_at, link.revoked_by = _now(), auth.user_id
        db.flush()
        activity.record(db, auth, project.id, "revoked", "deliverable", d.id,
                        f"{auth.user.name} revoked a review link for “{d.title}”", {"link_id": str(link.id)})
    return link_out(link)


# --- link sessions -----------------------------------------------------------------------------------

class SessionIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class GuestComment(BaseModel):
    id: uuid.UUID
    frame: int | None
    time_s: float | None
    x: float | None
    y: float | None
    body: str
    drawing: list[dict[str, Any]] | None
    parent_id: uuid.UUID | None
    author_name: str
    created_at: dt.datetime
    replies: list[GuestComment] = []


class GuestMedia(BaseModel):
    url: str
    expires_at: dt.datetime


class GuestItem(BaseModel):
    kind: str
    id: uuid.UUID
    label: str
    is_video: bool
    fps: float | None
    duration: float | None
    media: GuestMedia | None
    comments: list[GuestComment]


class GuestRound(BaseModel):
    number: int
    decision: str | None
    decided_by_name: str | None
    decided_at: dt.datetime | None


class GuestView(BaseModel):
    title: str
    round: GuestRound
    items: list[GuestItem]
    you: str
    csrf_token: str


class GuestSessionOut(BaseModel):
    you: str
    csrf_token: str


class GuestCommentIn(BaseModel):
    kind: str
    id: uuid.UUID
    body: str = Field(min_length=1, max_length=comments.BODY_MAX)
    frame: int | None = Field(None, ge=0)
    x: float | None = Field(None, ge=0, le=1)
    y: float | None = Field(None, ge=0, le=1)
    drawing: list[comments.Stroke] | None = Field(None, max_length=comments.MAX_STROKES)
    parent_id: uuid.UUID | None = None


class GuestDecisionIn(BaseModel):
    decision: Literal["approved", "changes"]


class Guest(types.SimpleNamespace):
    """The principal of a link request: one link session, acting for its link's company only."""
    session: LinkSession
    link: Link
    deliverable: Deliverable
    project: Project
    via: str = "review_link"


def _invalid() -> ApiError:
    return ApiError(status.HTTP_410_GONE, "link_invalid", "This review link is no longer valid.")


def _resolve(db: DB, fn: str, token_hash: bytes) -> tuple[uuid.UUID, uuid.UUID] | None:
    row = db.execute(text(f"select id, company_id from {fn}(:h)"), {"h": token_hash}).first()
    return (row.id, row.company_id) if row else None


def _check_link(db: DB, link: Link) -> tuple[Deliverable, Project]:
    if link.revoked_at is not None or link.expires_at <= _now():
        raise _invalid()
    d = db.get(Deliverable, link.deliverable_id)
    project = db.get(Project, link.project_id)
    if d is None or project is None:
        raise _invalid()
    from studio.people.team import team_mode
    if not team_mode(db, project.org_id):
        raise _invalid()
    return d, project


def _csrf(session_hash: bytes) -> str:
    key = get_settings().secret_key.encode()
    return hmac.new(key, b"studio_review:" + session_hash, hashlib.sha256).hexdigest()


def guest(request: Request, db: DBDep) -> Guest:
    """The link session named by the `studio_review` cookie, re-checked against its link on every request.
    Unsafe methods must carry the session's X-CSRF-Token."""
    token = request.cookies.get(COOKIE)
    if not token or len(token) > 200:
        raise not_found("Not found.")
    h = _hash(token)
    found = _resolve(db, "client_link_session_by_hash", h)
    if found is None:
        raise not_found("Not found.")
    set_company(db, found[1])
    sess = db.get(LinkSession, found[0])
    if sess is None or not hmac.compare_digest(bytes(sess.session_hash), h):
        raise not_found("Not found.")
    if sess.created_at < _now() - dt.timedelta(days=SESSION_DAYS):
        raise _invalid()
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        sent = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(sent.encode(), _csrf(h).encode()):
            raise ApiError(status.HTTP_403_FORBIDDEN, "csrf", "Missing or invalid CSRF token.")
    link = db.get(Link, sess.link_id)
    if link is None:
        raise _invalid()
    d, project = _check_link(db, link)
    sess.last_seen_at = _now()
    return Guest(session=sess, link=link, deliverable=d, project=project)


GuestDep = Annotated[Guest, Depends(guest)]


def _current_round(db: DB, g: Guest) -> Round:
    r = db.get(Round, g.deliverable.current_round_id) if g.deliverable.current_round_id else None
    if r is None:
        raise not_found("Nothing has been sent yet.")
    return r


def _guest_item(db: DB, r: Round, kind: str, subject_id: uuid.UUID) -> subjects.Subject:
    """An item of the current round, or 404: anything else in the project does not exist for a link holder."""
    if {"kind": kind, "id": str(subject_id)} not in (r.items or []):
        raise not_found("Not found.")
    s = subjects.load(db, kind, subject_id)
    if s is None or s.project_id != r.project_id:
        raise not_found("Not found.")
    return s


def _guest_comments(db: DB, s: subjects.Subject, r: Round) -> list[GuestComment]:
    open_, resolved = comments.threads(db, s, client_round_id=r.id, client_only=True)

    def conv(c: comments.CommentOut) -> GuestComment:
        return GuestComment(id=c.id, frame=c.frame, time_s=c.time_s, x=c.x, y=c.y, body=c.body, drawing=c.drawing,
                            parent_id=c.parent_id, author_name=c.author["name"], created_at=c.created_at,
                            replies=[conv(x) for x in c.replies])
    return [conv(c) for c in open_ + resolved]


def _media(media_id: uuid.UUID | None) -> GuestMedia | None:
    if media_id is None:
        return None
    url, expires = signing.sign(media_id)
    return GuestMedia(url=url, expires_at=dt.datetime.fromtimestamp(expires, dt.UTC))


def guest_view(db: DB, g: Guest) -> GuestView:
    r = _current_round(db, g)
    items = []
    for i in r.items or []:
        s = subjects.load(db, i["kind"], uuid.UUID(i["id"]))
        if s is None:
            continue
        items.append(GuestItem(kind=s.kind, id=s.id, label=s.label, is_video=s.is_video, fps=s.fps,
                               duration=s.duration, media=_media(s.media_id), comments=_guest_comments(db, s, r)))
    return GuestView(title=g.deliverable.title,
                     round=GuestRound(number=r.number, decision=r.decision, decided_by_name=r.decided_by_name,
                                      decided_at=r.decided_at),
                     items=items, you=g.session.display_name, csrf_token=_csrf(bytes(g.session.session_hash)))


@link_router.post("/review-links/{token}/session", status_code=201)
def open_session(token: str, body: SessionIn, request: Request, response: Response, db: DBDep) -> GuestSessionOut:
    from studio.security import ratelimit  # open-source-release 4.2
    client = request.client.host if request.client else "?"
    ratelimit.check_token_misses(client)
    if len(token) > 200:
        ratelimit.token_missed(client)
        raise not_found("Not found.")
    h = _hash(token)
    found = _resolve(db, "client_link_by_token_hash", h)
    if found is None:
        ratelimit.token_missed(client)
        raise not_found("Not found.")
    set_company(db, found[1])
    link = db.get(Link, found[0])
    if link is None or not hmac.compare_digest(bytes(link.token_hash), h):
        ratelimit.token_missed(client)
        raise not_found("Not found.")
    _check_link(db, link)
    ratelimit.check_link_session(db, link.id)
    session_token = secrets.token_urlsafe(32)
    sh = _hash(session_token)
    name = " ".join(body.name.split())
    sess = LinkSession(company_id=link.company_id, project_id=link.project_id, link_id=link.id, display_name=name,
                       session_hash=sh)
    db.add(sess)
    db.flush()
    response.set_cookie(COOKIE, session_token, max_age=SESSION_DAYS * 86400, httponly=True,
                        secure=get_settings().secure_cookies, samesite="lax", path=COOKIE_PATH)
    return GuestSessionOut(you=name, csrf_token=_csrf(sh))


@link_router.get("/review-link/round")
def guest_round(g: GuestDep, db: DBDep) -> GuestView:
    return guest_view(db, g)


@link_router.post("/review-link/comments", status_code=201)
def guest_comment(body: GuestCommentIn, g: GuestDep, db: DBDep) -> GuestComment:
    from studio.security import ratelimit  # open-source-release 4.2
    ratelimit.check_guest_comment(db, g.session.id)
    r = _current_round(db, g)
    s = _guest_item(db, r, body.kind, body.id)
    c = comments.create(db, s, g.link.company_id, comments.CommentIn(
        body=body.body, frame=body.frame, x=body.x, y=body.y, drawing=body.drawing, parent_id=body.parent_id),
        author_link_session_id=g.session.id, author_name=g.session.display_name, client_round_id=r.id)
    who = types.SimpleNamespace(user_id=None, via="system")
    activity.record(db, who, s.project_id, "commented", s.kind, s.id,
                    f"Client {g.session.display_name} commented on {s.label} (round {r.number})",
                    {"comment_id": str(c.id), "round": r.number, "deliverable_id": str(g.deliverable.id)})
    out = comments.outs(db, [c], s.fps)[0]
    return GuestComment(id=out.id, frame=out.frame, time_s=out.time_s, x=out.x, y=out.y, body=out.body,
                        drawing=out.drawing, parent_id=out.parent_id, author_name=out.author["name"],
                        created_at=out.created_at)


@link_router.post("/review-link/decision")
def guest_decision(body: GuestDecisionIn, g: GuestDep, db: DBDep) -> GuestView:
    r = db.scalar(select(Round).where(Round.id == g.deliverable.current_round_id).with_for_update())
    if r is None:
        raise not_found("Nothing has been sent yet.")
    if r.decision is not None:
        raise ApiError(status.HTTP_409_CONFLICT, "already_decided",
                       f"Round {r.number} was already {'approved' if r.decision == 'approved' else 'sent back'} "
                       f"by {r.decided_by_name}.")
    r.decision, r.decided_by_name, r.decided_by_session_id, r.decided_at = (
        body.decision, g.session.display_name, g.session.id, _now())
    db.flush()
    who = types.SimpleNamespace(user_id=None, via="system")
    words = "approved" if body.decision == "approved" else "requested changes on"
    activity.record(db, who, g.project.id, "decided", "deliverable", g.deliverable.id,
                    f"Client {g.session.display_name} {words} “{g.deliverable.title}”, round {r.number}",
                    {"decision": body.decision, "round": r.number})
    return guest_view(db, g)

