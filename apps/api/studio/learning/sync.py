# SPDX-License-Identifier: AGPL-3.0-or-later
"""`packs.sync`: bring every company up to date with the library file, copying nothing.

Run per company (one job each), queued at API start and whenever the library file's digest changes:
  - every library prompt gets a `company_prompts` row pointing at the library's live version (a `seed`
    promotion), and every library rubric a `company_rubrics` row, when the company has none yet;
  - companies are told (one notification to each person who may promote) which prompts have newer library
    versions than the one they run. Those newer versions are candidates by derivation (`newer_versions`),
    computed on read: no library text or version is copied into the company's database.
"""
from __future__ import annotations

import dataclasses
import logging
import threading
import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from studio import library
from studio.jobs.context import JobContext
from studio.jobs.registry import handler
from studio.learning.models import CompanyPrompt, CompanyPromptVersion, CompanyRubric

log = logging.getLogger(__name__)
KIND = "packs.sync"


def _install_links() -> None:
    """Workers load this module (HANDLER_MODULES), so review events fired in a job reach the trace links."""
    from studio.learning import clusters, links
    links.install()
    clusters.install()
    from studio.learning import evals
    evals.install()


_install_links()

# learning-loop's other job kinds register through this module (already in jobs.registry.HANDLER_MODULES).
from studio.learning import evalruns, patterns  # noqa: E402,F401  (evals.run, patterns.suggest)

NOTICE = "library_update"


@dataclasses.dataclass
class SyncResult:
    seeded_prompts: list[str]
    seeded_rubrics: list[str]
    newer: dict[str, list[str]]  # prompt key -> newer library version labels
    notified: int


def base_number(db: Session, lib: library.Library, row: CompanyPrompt) -> int | None:
    """The library number the company's live version is (or was made from)."""
    if row.live_origin == "library":
        v = lib.prompt_version(str(row.live_version_id))
        return v.number if v else None
    cv = db.get(CompanyPromptVersion, row.live_version_id)
    if cv is None:
        return None
    return int(cv.label.partition(".")[0])  # `6.1` and `6.2` are both built on library v6


def newer_versions(db: Session, lib: library.Library, row: CompanyPrompt) -> list[library.PromptVersion]:
    """Library versions of the prompt newer than the company's live one: offered as candidates, never live."""
    n = base_number(db, lib, row)
    if n is None:
        return []
    return [v for v in lib.versions(row.prompt_key) if v.number > n and v.status != "retired"]


def _leads(db: Session, company_id: uuid.UUID) -> list[uuid.UUID]:
    from studio.learning.perms import PROMPTS_PROMOTE
    from studio.people.permissions import allows
    rows = db.execute(text("select distinct user_id, role from memberships where company_id = :c"),
                      {"c": str(company_id)}).all()
    return sorted({u for u, role in rows if allows(role, PROMPTS_PROMOTE)}, key=str)


def sync_company(db: Session, company_id: uuid.UUID | str, lib: library.Library | None = None) -> SyncResult:
    """`db` acts for `company_id`. Idempotent: a second run seeds nothing and repeats no notice."""
    from studio.prompts.resolve import live_row
    lib = lib or library.current()
    cid = uuid.UUID(str(company_id))
    have = set(db.scalars(select(CompanyPrompt.prompt_key)))
    seeded_p = []
    for key in sorted(lib.prompts):
        if key in have or not any(v.status == "live" for v in lib.prompt_versions.get(key, [])):
            continue
        live_row(db, cid, key)
        seeded_p.append(key)
    have_r = set(db.scalars(select(CompanyRubric.rubric_key)))
    seeded_r = []
    for key in sorted(lib.rubrics):
        if key in have_r:
            continue
        try:
            live = lib.live_rubric_version(key)
        except library.LibraryKeyMissing:
            continue
        db.execute(text("insert into company_rubrics (company_id, rubric_key, live_version_id, live_origin) "
                        "values (:c, :k, :v, 'library') on conflict (company_id, rubric_key) do nothing"),
                   {"c": str(cid), "k": key, "v": live.id})
        seeded_r.append(key)

    newer: dict[str, list[str]] = {}
    for row in db.scalars(select(CompanyPrompt).order_by(CompanyPrompt.prompt_key)):
        if row.prompt_key not in lib.prompts:
            continue
        vs = newer_versions(db, lib, row)
        if vs:
            newer[row.prompt_key] = [v.label for v in vs]
    notified = 0
    if newer:
        names = ", ".join(f"{k} (v{', v'.join(labels)})" for k, labels in sorted(newer.items()))
        message = f"The prompt library has newer versions to try: {names}. They are candidates; live prompts are unchanged."
        from studio.projects.notifications import notify
        for uid in _leads(db, cid):
            seen = db.execute(text("select 1 from notifications where company_id = :c and user_id = :u "
                                   "and kind = :k and text = :t"),
                              {"c": str(cid), "u": str(uid), "k": NOTICE, "t": message}).first()
            if seen is None:
                notify(db, cid, uid, NOTICE, message, link="/library")
                notified += 1
    return SyncResult(seeded_p, seeded_r, newer, notified)


@handler(KIND, pool="llm", max_attempts=3)
def run(ctx: JobContext) -> dict:
    from studio.db import tenant_session
    with tenant_session(ctx.company_id) as db:
        r = sync_company(db, ctx.company_id)
    return {"seeded_prompts": r.seeded_prompts, "seeded_rubrics": r.seeded_rubrics, "newer": r.newer,
            "notified": r.notified, "library_digest": library.current().digest}


# --- queuing ------------------------------------------------------------------------------------------

_lock = threading.Lock()
_queued_for: str | None = None  # library digest last queued by this process


def enqueue_all(*, force: bool = False, only: list | None = None) -> int:
    """Queue one packs.sync per company (or per company in `only`), unless this process already did for this
    library digest or one is still waiting. Never raises (start-up must survive a database that is not ready)."""
    global _queued_for
    from studio.db import owner_engine, tenant_session
    from studio.jobs import queue
    try:
        digest = library.current().digest
    except Exception as e:  # noqa: BLE001 - no library file: nothing to sync
        log.warning("packs.sync not queued: %s", e)
        return 0
    with _lock:
        if digest == _queued_for and not force:
            return 0
        try:
            with owner_engine().connect() as c:
                companies = [r[0] for r in c.execute(text(
                    "select c.id from companies c where not exists (select 1 from jobs j where j.company_id = c.id "
                    "and j.kind = :k and j.state in ('queued', 'running'))"), {"k": KIND})]
            if only is not None:
                wanted = {str(c) for c in only}
                companies = [c for c in companies if str(c) in wanted]
            for cid in companies:
                with tenant_session(cid) as db:
                    queue.enqueue(db, cid, KIND, {"library_digest": digest})
        except Exception as e:  # noqa: BLE001
            log.warning("packs.sync not queued: %s", str(e).splitlines()[0][:300])
            return 0
        _queued_for = digest
        return len(companies)


def after_pack_load() -> None:
    """After a pack load (start-up, reload): queue the syncs. Tests queue them explicitly instead, so a
    test's worker never claims a sync it did not ask for."""
    from studio.config import get_settings
    if not get_settings().is_test:
        enqueue_all()
