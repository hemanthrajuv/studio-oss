# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop permissions (design: "Endpoints and permissions")."""
from studio.people.permissions import Role, register

_O, _P, _D, _A, _E, _R, _C = tuple(Role)
_TEAM = (_O, _P, _D, _A, _E, _R)

TRACES_VIEW = register("traces.view", _TEAM, "See run traces: every step, model call, cost and prompt version.")
LEARNING_VIEW = register("learning.view", _TEAM,
                         "Read the prompt library, rejection patterns, rubrics, eval runs and model picks.")
PROMPTS_EDIT = register("prompts.edit", (_O, _P, _D), "Write new candidate prompt versions.")
PROMPTS_PROMOTE = register("prompts.promote", (_O, _D),
                           "Make a candidate prompt live after it wins an eval, or roll back.")
EVALS_MANAGE = register("evals.manage", (_O, _D), "Edit and activate rubric versions and manage eval sets.")
EVALS_RUN = register("evals.run", (_O, _P, _D), "Start eval runs (paid runs also need generation.run and a quote).")
