# SPDX-License-Identifier: AGPL-3.0-or-later
"""people-and-roles part 1: seven roles, membership details, project members

Revision ID: 0002_1
Revises: 0001
Create Date: 2026-12-10

The `role` enum replaces foundations' owner|member text role; existing `member` rows become `producer`.
Downgrade maps producer, director, artist and editor back to `member` and removes client and reviewer
memberships (foundations cannot express their limits, and `member` would give them full access).
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0002_1"
down_revision = "0001"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
ROLES = ("owner", "producer", "director", "artist", "editor", "reviewer", "client")


def upgrade() -> None:
    values = ", ".join(f"'{r}'" for r in ROLES)
    op.execute(f"""
create type role as enum ({values});

alter table memberships drop constraint if exists memberships_role_check;
alter table memberships alter column role type role
    using (case role when 'member' then 'producer' else role end)::role;
alter table memberships add column joined_at timestamptz not null default now();
update memberships set joined_at = created_at;
alter table memberships add column invited_by uuid references users(id) on delete set null;

create table project_members (
    company_id uuid not null,
    project_id uuid not null,
    user_id uuid not null references users(id) on delete cascade,
    role role not null,
    added_by uuid references users(id) on delete set null,
    added_at timestamptz not null default now(),
    primary key (project_id, user_id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index project_members_company_user on project_members(company_id, user_id);

alter table project_members enable row level security;
create policy tenant_isolation on project_members
    using (company_id = {COMPANY}) with check (company_id = {COMPANY});
grant select, insert, update, delete on project_members to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("""
drop table if exists project_members;
-- Foundations has no limited role: a client or reviewer kept as `member` would gain full access,
-- so their memberships are removed rather than widened.
delete from memberships where role in ('client', 'reviewer');
alter table memberships drop column if exists invited_by;
alter table memberships drop column if exists joined_at;
alter table memberships alter column role type text
    using (case role when 'owner' then 'owner' else 'member' end);
alter table memberships add constraint memberships_role_check check (role in ('owner', 'member'));
drop type if exists role;
""")
