# SPDX-License-Identifier: AGPL-3.0-or-later
"""takes-and-edits 1.2: permissions and item types. An editor can retrim (takes.edit) but not choose a
take (takes.choose); a director can do both. The retrim route itself is covered in test_takes_salvage."""
import uuid

from sqlalchemy import text

from studio.db import owner_engine, tenant_session
from studio.people.item_types import ITEM_TYPES, item_exists
from studio.people.permissions import allows
from studio.takes import perms


def test_grants():
    assert allows("editor", perms.TAKES_EDIT) and not allows("editor", perms.TAKES_CHOOSE)
    assert allows("director", perms.TAKES_EDIT) and allows("director", perms.TAKES_CHOOSE)
    assert allows("artist", perms.TAKES_EDIT) and not allows("artist", perms.TAKES_CHOOSE)
    assert allows("producer", perms.TAKES_CHOOSE) and allows("owner", perms.TAKES_CHOOSE)
    assert allows("editor", perms.AUDIO_EDIT) and not allows("artist", perms.AUDIO_EDIT)
    for role in ("reviewer", "client"):
        assert not allows(role, perms.TAKES_EDIT) and not allows(role, perms.TAKES_CHOOSE)
        assert not allows(role, perms.AUDIO_EDIT)


def test_item_types(person):
    assert {perms.TAKE, perms.AUDIO_CLIP, perms.VOICE, perms.BLOCKING_RUN} <= set(ITEM_TYPES)
    pid = uuid.UUID(person.project()["id"])
    with owner_engine().begin() as c:
        shot = c.execute(text("insert into shots (company_id, project_id, code) values (:c, :p, '1') returning id"),
                         {"c": person.company_id, "p": pid}).scalar()
        run = c.execute(text("insert into blocking_runs (company_id, project_id, shot_id, n) "
                             "values (:c, :p, :s, 1) returning id"), {"c": person.company_id, "p": pid, "s": shot}).scalar()
        take = c.execute(text("insert into takes (company_id, project_id, shot_id, relation, model_id, provider_id) "
                              "values (:c, :p, :s, 'reroll', 'm', 'p') returning id"),
                         {"c": person.company_id, "p": pid, "s": shot}).scalar()
    other = uuid.UUID(person.project("Another")["id"])
    with tenant_session(person.company_id) as db:
        assert item_exists(db, perms.BLOCKING_RUN, pid, run) and item_exists(db, perms.TAKE, pid, take)
        assert not item_exists(db, perms.TAKE, other, take)
        assert not item_exists(db, perms.VOICE, pid, uuid.uuid4())
