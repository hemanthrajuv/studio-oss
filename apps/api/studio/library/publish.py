# SPDX-License-Identifier: AGPL-3.0-or-later
"""`publish`: a company's winning prompt version becomes the next library version.

    python -m studio.library publish cards.shot 6.1 --company <workspace id or exact name> [--live]

Reads the version from the maintainer's own Studio database (`--database-url`, else DATABASE_URL, else
STUDIO_DATABASE_URL), refuses unless it won an eval run on the company's live rubric version, and appends it to
the library as the next number with `source=company`, its why and an evidence summary: means, passes, cases,
the rubric version and the version it beat. No company name or id, user or case input is written. `--live`
makes it the library default for new companies (existing companies see it as a candidate). The file and its
dump are rewritten here; they ship only through an ordinary reviewed commit.
"""
from __future__ import annotations

import os
import pathlib
import uuid

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection

from studio.library import imports, loader, tool
from studio.library.schema import jtext


class PublishRefused(Exception):
    pass


def _url(database_url: str | None) -> str:
    url = database_url or os.environ.get("DATABASE_URL") or os.environ.get("STUDIO_DATABASE_URL")
    if not url:
        from studio.config import get_settings
        url = get_settings().owner_url
    if url.startswith("postgresql://") or url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url.split("://", 1)[1]
    return url


def _company(c: Connection, ref: str) -> uuid.UUID:
    try:
        row = c.execute(text("select id from companies where id = :i"), {"i": str(uuid.UUID(ref))}).first()
        if row:
            return row[0]
    except ValueError:
        pass
    rows = c.execute(text("select id from companies where lower(name) = lower(:n)"), {"n": ref}).all()
    if len(rows) == 1:
        return rows[0][0]
    if len(rows) > 1:
        raise PublishRefused(f"more than one workspace is named {ref!r}; pass its id instead")
    raise PublishRefused(f"no workspace {ref!r}")


def _rubric(c: Connection, lib: loader.Library, company_id: uuid.UUID, rubric_version_id: str):
    """(rubric key, label, is the company's live version of that rubric)."""
    rv = lib.rubric_version(rubric_version_id)
    if rv is not None:
        key, label = rv.rubric_key, rv.label
    else:
        row = c.execute(text("select rubric_key, label from company_rubric_versions where id = :i"),
                        {"i": rubric_version_id}).first()
        if row is None:
            return None, "?", False
        key, label = row
    live = c.execute(text("select live_version_id::text from company_rubrics where company_id = :c "
                          "and rubric_key = :k"), {"c": company_id, "k": key}).scalar()
    if live is None:
        try:
            live = lib.live_rubric_version(key).id
        except loader.LibraryKeyMissing:
            live = None
    return key, label, live == rubric_version_id


def _label_of(c: Connection, lib: loader.Library, version_id: str) -> str:
    v = lib.prompt_version(version_id)
    if v is not None:
        return v.label
    return c.execute(text("select label from company_prompt_versions where id = :i"), {"i": version_id}).scalar() \
        or "?"


def publish(prompt_key: str, version: str, *, company: str, live: bool = False, database_url: str | None = None,
            directory: pathlib.Path | str | None = None) -> str:
    directory = pathlib.Path(directory) if directory else tool.library_dir()
    lib = loader.load(tool.sqlite_path(directory))
    try:
        lib.prompt(prompt_key)  # a key the library does not have cannot gain versions this way
    except loader.LibraryKeyMissing as e:
        raise PublishRefused(str(e)) from None
    engine = create_engine(_url(database_url))
    try:
        with engine.connect() as c:
            cid = _company(c, company)
            cv = c.execute(text(
                "select id::text, label, text, variables, why from company_prompt_versions where company_id = :c "
                "and prompt_key = :k and (label = :v or id::text = :v)"),
                {"c": cid, "k": prompt_key, "v": version}).first()
            if cv is None:
                raise PublishRefused(f"the workspace has no version {version} of {prompt_key}")
            vid, label, body, variables, why = cv
            runs = c.execute(text(
                "select id, rubric_version_id::text, live_version_id::text, candidate_mean, live_mean, "
                "candidate_passed, live_passed, cases from eval_runs where company_id = :c and prompt_key = :k "
                "and candidate_version_id = :v and status = 'done' and won "
                "order by finished_at desc nulls last, created_at desc"),
                {"c": cid, "k": prompt_key, "v": vid}).all()
            run = None
            for r in runs:
                rkey, rlabel, current = _rubric(c, lib, cid, r[1])
                if current:
                    run = (r, rkey, rlabel)
                    break
            arena = None
            if run is None:  # evals-and-arena 6.1: a significant arena win behind a promotion is evidence too
                from studio.evals import feeds
                arena = feeds.publish_evidence(c, cid, prompt_key, vid)
                from_v = c.execute(text(
                    "select from_version_id::text from prompt_promotions where company_id = :c and prompt_key = :k "
                    "and to_version_id = :v and kind = 'promote' order by promoted_at desc limit 1"),
                    {"c": cid, "k": prompt_key, "v": vid}).scalar() if arena else None
            if run is None and arena is None:
                stale = " (its wins were on a rubric version that is no longer live)" if runs else ""
                raise PublishRefused(f"{prompt_key} {label} has no won eval run on the workspace's live rubric "
                                     f"version{stale} and no significant arena win; run an eval and win it first")
            if run is not None:
                r, rkey, rlabel = run
                beat = _label_of(c, lib, r[2])
            else:
                beat = _label_of(c, lib, from_v) if from_v else "?"
    finally:
        engine.dispose()

    same = next((v for v in lib.versions(prompt_key) if v.text == body), None)
    if same is not None:
        raise PublishRefused(f"{prompt_key} v{same.label} already has this text")
    evidence = {"won": True, "beat": f"v{beat}", "rubric": f"{rkey} v{rlabel}",
                "candidate_mean": float(r[3]) if r[3] is not None else None,
                "live_mean": float(r[4]) if r[4] is not None else None,
                "candidate_passed": r[5], "live_passed": r[6], "cases": r[7]} if arena is None else \
        {**arena, "beat": f"v{beat}"}
    rows = tool.load_rows(directory)
    row = imports.add_prompt_version(
        rows, key=prompt_key, text=body, variables=jtext(_declared(lib, prompt_key, variables)),
        why=(why or "").strip() or f"Won its eval against v{beat}.", source="company",
        source_ref=f"company version {label}", created_by="publish", evidence=evidence, live=live)
    tool.save(rows, directory)
    return f"{prompt_key} v{row['number']} ({row['status']}) from company version {label}"


def _declared(lib, prompt_key: str, variables) -> list:
    """Variables as stored, keeping the trust the key's live library version declares (agent-security 2.2)."""
    from studio.prompts.trust import declare
    try:
        live = lib.live_prompt_version(prompt_key)
    except Exception:
        live = None
    return declare(variables or [], dict(getattr(live, "trust", ()) or ()))
