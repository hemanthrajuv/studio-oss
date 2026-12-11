# SPDX-License-Identifier: AGPL-3.0-or-later
"""The board side of projects-and-board (tasks, notifications, budgets, desk and home): one place for
main.py to mount their routers, so later additions here never touch main.py again."""
from __future__ import annotations

from fastapi import APIRouter


def routers() -> list[APIRouter]:
    from studio.projects import budgets, desk, notifications, tasks
    return [tasks.router, notifications.router, budgets.router, desk.router]
