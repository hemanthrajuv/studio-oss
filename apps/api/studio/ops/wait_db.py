# SPDX-License-Identifier: AGPL-3.0-or-later
"""python -m studio.ops.wait_db [--timeout S]: wait until the database accepts connections."""
from studio.ops.waiting import database_ready, wait

if __name__ == "__main__":
    wait("the database", database_ready, None)
