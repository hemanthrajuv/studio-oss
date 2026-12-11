# SPDX-License-Identifier: AGPL-3.0-or-later
"""python -m studio.ops.wait_schema [--timeout S]: wait until the migrations have brought the database to
this release's schema (the API and workers start after this)."""
from studio.ops.waiting import schema_ready, wait

if __name__ == "__main__":
    wait("the schema", schema_ready, None)
