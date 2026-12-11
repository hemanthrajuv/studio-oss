# SPDX-License-Identifier: AGPL-3.0-or-later
"""`prompts.resolve()`: the one way feature code gets a prompt's text, so the version used is always known.

    p = prompts.resolve(db, company_id, "keyframe.still")          # the company's live version
    p = prompts.resolve(db, company_id, "keyframe.still", pin="5") # a workflow's pinned version
    text = p.render(subject=..., ...)
    gateway.complete(..., prompt_version_id=p.version_id)          # recorded on model_calls
    prompts.stamp(db, "keyframe", keyframe_id, p)                 # recorded on the output

The live pointer is the company's (`company_prompts`); the text comes from the library file (read-only,
cached by digest) or from the company's own version (`company_prompt_versions`). Nothing is copied: a
company with no row for a key gets the library's live version on first resolve, recorded as a `seed`
promotion. Code-registered default texts are never read here. Texts are data: they are rendered into
prompts by plain placeholder substitution and never evaluated.
"""
from __future__ import annotations

import dataclasses
import re
import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from studio import library
from studio.learning.models import CompanyPrompt, CompanyPromptVersion
from studio.library import LibraryKeyMissing
from studio.prompts import trust as trust_mod

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


class PromptVersionNotFound(LookupError):
    pass


@dataclasses.dataclass(frozen=True)
class ResolvedPrompt:
    key: str
    version_id: uuid.UUID
    label: str               # "5" for a library version, "5.1" for a company one
    text: str
    variables: tuple[str, ...]
    origin: str              # library | company
    trust: tuple[tuple[str, str], ...] = ()   # declared (name, trusted|untrusted); see studio.prompts.trust

    def render(self, **values: Any) -> Any:
        """Fill `{{name}}` placeholders. A missing value is an error, so a prompt is never sent half-filled.
        A plain string, or a list of parts (str | Untrusted) when the version declares untrusted variables;
        a value of the wrong kind for its variable's trust raises `TrustError` (agent-security 2.2)."""
        return trust_mod.render(self.key, self.label, self.text, self.variables, dict(self.trust), values)

    def lineage(self) -> dict[str, str]:
        return {"prompt_key": self.key, "prompt_version_id": str(self.version_id), "prompt_version": self.label,
                "prompt_origin": self.origin}


def _from_library(v: library.PromptVersion) -> ResolvedPrompt:
    return ResolvedPrompt(v.prompt_key, uuid.UUID(v.id), v.label, v.text, tuple(v.variables), "library",
                          tuple(getattr(v, "trust", ()) or ()))


def _from_company(v: CompanyPromptVersion) -> ResolvedPrompt:
    # A workspace's own version keeps the trust its library base declared for the same variable names.
    base = library.current().prompt_version(str(v.base_version_id)) if v.base_version_id else None
    names = tuple(v.variables or ())
    trust = tuple((n, t) for n, t in (getattr(base, "trust", ()) or ()) if n in names)
    return ResolvedPrompt(v.prompt_key, v.id, v.label, v.text, names, "company", trust)


def version(db: Session, key: str, ref: str | uuid.UUID) -> ResolvedPrompt:
    """A version of `key` by id or label, from the library or the company's own versions."""
    lib = library.current()
    lib.prompt(key)  # a key missing from the library is a clear error
    ref_s = str(ref)
    for v in lib.versions(key):
        if v.id == ref_s or v.label == ref_s:
            return _from_library(v)
    q = select(CompanyPromptVersion).where(CompanyPromptVersion.prompt_key == key)
    try:
        q = q.where(CompanyPromptVersion.id == uuid.UUID(ref_s))
    except ValueError:
        q = q.where(CompanyPromptVersion.label == ref_s)
    cv = db.scalars(q).first()
    if cv is None:
        raise PromptVersionNotFound(f"prompt {key} has no version {ref_s}")
    return _from_company(cv)


def live_row(db: Session, company_id: uuid.UUID | str, key: str, *, by: uuid.UUID | None = None) -> CompanyPrompt:
    """The company's live pointer for `key`, made from the library's live version on first use."""
    row = db.scalars(select(CompanyPrompt).where(CompanyPrompt.company_id == company_id,
                                                 CompanyPrompt.prompt_key == key)).first()
    if row is not None:
        return row
    live = library.current().live_prompt_version(key)  # LibraryKeyMissing for an unknown key
    inserted = db.execute(text(
        "insert into company_prompts (company_id, prompt_key, live_version_id, live_origin, live_by) "
        "values (:c, :k, :v, 'library', :by) on conflict (company_id, prompt_key) do nothing returning id"),
        {"c": str(company_id), "k": key, "v": live.id, "by": by}).scalar()
    if inserted is not None:
        db.execute(text("insert into prompt_promotions (company_id, prompt_key, to_version_id, kind, evidence, "
                        "promoted_by) values (:c, :k, :v, 'seed', cast(:e as jsonb), :by)"),
                   {"c": str(company_id), "k": key, "v": live.id, "by": by,
                    "e": '{"library_version": "%s"}' % live.label})
    return db.scalars(select(CompanyPrompt).where(CompanyPrompt.company_id == company_id,
                                                  CompanyPrompt.prompt_key == key)).one()


def resolve(db: Session, company_id: uuid.UUID | str, key: str, *, pin: str | uuid.UUID | None = None,
            by: uuid.UUID | None = None) -> ResolvedPrompt:
    """The company's live version of `key` (or the pinned one). `db` acts for `company_id` (RLS)."""
    if pin is not None:
        return version(db, key, pin)
    row = live_row(db, company_id, key, by=by)
    if row.live_origin == "library":
        v = library.current().prompt_version(str(row.live_version_id))
        if v is None:
            raise LibraryKeyMissing(f"prompt {key}: live version {row.live_version_id} is not in the library file")
        return _from_library(v)
    cv = db.get(CompanyPromptVersion, row.live_version_id)
    if cv is None:
        raise PromptVersionNotFound(f"prompt {key}: live version {row.live_version_id} not found")
    return _from_company(cv)


STAMPABLE = {"keyframe": "keyframes", "take": "takes"}


def stamp(db: Session, kind: str, item_id: uuid.UUID | str, p: ResolvedPrompt) -> None:
    """Record the version that made an output on the output itself (its `prompt_version_id`)."""
    table = STAMPABLE[kind]
    db.execute(text(f"update {table} set prompt_version_id = :v where id = :i"),
               {"v": str(p.version_id), "i": str(item_id)})
