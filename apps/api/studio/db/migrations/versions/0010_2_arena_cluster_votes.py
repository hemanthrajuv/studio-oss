# SPDX-License-Identifier: AGPL-3.0-or-later
"""evals-and-arena part 2: make sure the arena_cluster_votes view exists

Revision ID: 0010_2
Revises: 0013_1
Create Date: 2026-12-11

The view was added to 0010_1 after that revision had first been committed, so a database that applied the
earlier 0010_1 has no view and learning-loop's clusters fail on it. This revision (re)creates it the same way;
on a database that already has it, nothing changes. The view belongs to 0010_1, so downgrading this revision
leaves it in place.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0010_2"
down_revision = "0013_1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(f"""
create or replace view arena_cluster_votes with (security_invoker = true) as
select v.company_id, v.id as vote_id, v.battle_id, p.id as pool_id, p.project_id, v.reason_code, x.prompt_key,
       v.voter_id, v.note, v.created_at
from arena_votes v
join arena_battles b on b.id = v.battle_id
join arena_pools p on p.id = b.pool_id
cross join lateral (select distinct k from (values (b.a_output->>'prompt_key'), (b.b_output->>'prompt_key')) t(k)
                    where k is not null) x(prompt_key)
where v.choice = 'both_bad';
grant select on arena_cluster_votes to {APP_ROLE};
""")


def downgrade() -> None:
    pass
