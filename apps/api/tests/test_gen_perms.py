# SPDX-License-Identifier: AGPL-3.0-or-later
"""generation-core 1.2: permissions and item types. Quote and accept routes come with group 6; here the
grants they will check are verified: an artist may ask for a quote (generation.run) but not say yes to a
paid one (generation.spend); a director may do both."""
import uuid

from sqlalchemy import text

from peoplehelpers import new_member
from studio.db import owner_engine, tenant_session
from studio.generation import perms
from studio.people.item_types import ITEM_TYPES, item_exists
from studio.people.permissions import allows


def test_artist_can_quote_but_not_accept_director_can():
    assert allows("artist", perms.GENERATION_RUN) and not allows("artist", perms.GENERATION_SPEND)
    assert allows("director", perms.GENERATION_RUN) and allows("director", perms.GENERATION_SPEND)
    assert allows("producer", perms.JOBS_MANAGE) and not allows("director", perms.JOBS_MANAGE)
    assert allows("owner", perms.PROVIDERS_MANAGE) and not allows("producer", perms.PROVIDERS_MANAGE)
    assert allows("producer", perms.MODELS_MANAGE) and not allows("artist", perms.MODELS_MANAGE)
    assert not allows("client", perms.GENERATION_RUN) and not allows("client", perms.GENERATION_SPEND)


def test_keyframe_and_quote_item_types(person):
    assert {perms.KEYFRAME, perms.QUOTE} <= set(ITEM_TYPES)
    project = person.project()
    pid = uuid.UUID(project["id"])
    with owner_engine().begin() as c:
        shot = c.execute(text("insert into shots (company_id, project_id, code) values (:c, :p, '1') returning id"),
                         {"c": person.company_id, "p": pid}).scalar()
        kf = c.execute(text("insert into keyframes (company_id, project_id, shot_id, model_id, provider_id) "
                            "values (:c, :p, :s, 'mock:image', 'mock') returning id"),
                       {"c": person.company_id, "p": pid, "s": shot}).scalar()
        q = c.execute(text("insert into quotes (company_id, project_id, purpose, request) "
                           "values (:c, :p, 'keyframe', '{}') returning id"),
                      {"c": person.company_id, "p": pid}).scalar()
    with tenant_session(person.company_id) as db:
        assert item_exists(db, perms.KEYFRAME, pid, kf) and item_exists(db, perms.QUOTE, pid, q)
        assert not item_exists(db, perms.KEYFRAME, pid, uuid.uuid4())
    other = person.project("Another")
    with tenant_session(person.company_id) as db:
        assert not item_exists(db, perms.KEYFRAME, uuid.UUID(other["id"]), kf)


def test_only_owner_manages_providers(person):
    producer = new_member(person, "producer")
    assert producer.client.get("/api/providers").status_code == 403
    assert person.client.get("/api/providers").status_code == 200
