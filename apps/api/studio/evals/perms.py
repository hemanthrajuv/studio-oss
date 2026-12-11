# SPDX-License-Identifier: AGPL-3.0-or-later
"""evals-and-arena permissions (design: "Endpoints (under /api) and permissions"). Clients and guests get none."""
from studio.people.permissions import Role, register

_O, _P, _D, _A, _E, _R, _C = tuple(Role)

ARENA_VOTE = register("arena.vote", (_O, _P, _D, _A, _E, _R),
                      "Vote in blind arena battles and see arena pools and their ratings.")
ARENA_MANAGE = register("arena.manage", (_O, _P, _D), "Create and close arena pools.")
EVALS_LABEL = register("evals.label", (_O, _P, _D, _R),
                       "Label outputs blind for judge calibration.")
