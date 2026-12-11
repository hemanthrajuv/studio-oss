# SPDX-License-Identifier: AGPL-3.0-or-later
from sqlalchemy import create_engine, text

import pytest

from studio.config import get_settings
from studio.db import DatabaseUnreachable, check_database


def test_settings_use_test_database_in_test_env():
    s = get_settings()
    assert s.is_test
    assert s.owner_url == s.test_database_url
    assert "studio_app" in s.app_url


def test_connects_to_test_database(database):
    with database.connect() as c:
        assert c.execute(text("select current_database()")).scalar().startswith("studio_test")


def test_unreachable_database_fails_clearly():
    dead = create_engine("postgresql+psycopg://nobody:x@127.0.0.1:1/none",
                         connect_args={"connect_timeout": 2})
    with pytest.raises(DatabaseUnreachable, match="database unreachable"):
        check_database(dead)
