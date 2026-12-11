# SPDX-License-Identifier: AGPL-3.0-or-later
"""review-and-approval 7.1: pictures attached to a model call (the judge's frame grid) must be pictures the
caller can view in that project. The fake adapter records what was sent."""
import pytest

from genshothelpers import media, picture
from peoplehelpers import new_member, uid
from reviewhelpers import scene
from studio.db import tenant_session
from studio.llm import gateway
from studio.llm.base import LLMError
from studio.llm.fake import FAKE


def asset(person, project_id, seed=7):
    with tenant_session(person.company_id) as db:
        return media(db, person.company_id, project_id, picture(seed))


def call(person, project_id, images, user_id=None):
    return gateway.complete(feature="review.judge", system="Judge the frames.", prompt="Score these.",
                            model="claude-opus-5-5", company_id=person.company_id, project_id=project_id,
                            user_id=user_id, images=images)


def test_fake_records_the_pictures_in_order(person):
    pid, _, _ = scene(person)
    a, b = asset(person, pid, 1), asset(person, pid, 2)
    FAKE.reset()
    call(person, pid, [b, a], user_id=uid(person))
    sent = FAKE.calls[-1].images
    assert [i.media_id for i in sent] == [str(b), str(a)]
    assert sent[0].media_type == "image/png" and sent[0].data.startswith(b"\x89PNG")


def test_another_projects_picture_is_refused(person):
    mine, _, _ = scene(person, "Lighthouse")
    theirs, _, _ = scene(person, "Harbour")
    other_pic = asset(person, theirs)
    FAKE.reset()
    with pytest.raises(LLMError, match="not in this project"):
        call(person, mine, [other_pic], user_id=uid(person))
    assert FAKE.calls == []  # refused before any model was reached


def test_another_companys_picture_is_refused(person, other):
    mine, _, _ = scene(person)
    theirs, _, _ = scene(other)
    with pytest.raises(LLMError, match="not an image in this company"):
        call(person, mine, [asset(other, theirs)])


def test_a_person_who_cannot_view_the_project_cannot_send_its_pictures(person):
    pid, _, _ = scene(person)
    pic = asset(person, pid)
    client = new_member(person, "client", "Cleo Client")  # in the workspace, not on this project
    with pytest.raises(LLMError, match="project you can view"):
        call(person, pid, [pic], user_id=uid(client))
    assert person.client.post(f"/api/projects/{pid}/members",
                              json={"user_id": uid(client), "role": "client"}).status_code in (200, 201)
    call(person, pid, [pic], user_id=uid(client))
    assert FAKE.calls[-1].images[0].media_id == str(pic)


def test_bad_ids_are_refused(person):
    pid, _, _ = scene(person)
    with pytest.raises(LLMError):
        call(person, pid, ["not-a-uuid"])
