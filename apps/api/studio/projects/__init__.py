# SPDX-License-Identifier: AGPL-3.0-or-later
"""Projects and the board: templates and stages, gates, activity, tasks, budgets, the desk.

Later changes plug into this package through `registry` (gate requirements, snapshots, next steps),
`activity.record()` and `gates.require_passed()`, and refer to stages by kind (`kinds.STAGE_KINDS`).
"""
