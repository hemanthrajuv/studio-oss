# SPDX-License-Identifier: AGPL-3.0-or-later
"""people-and-roles part 2: invitations, their acceptances, and the token lookup

Revision ID: 0002_2
Revises: 0004_5
Create Date: 2026-12-10

Only the sha256 of an invitation token is stored. The person accepting is not yet a member of the
inviting company, so row-level security would hide the invitation from them: the lookup goes through
the SECURITY DEFINER function `invitation_by_token_hash(hash)`, which returns the one row the hash
names (holding the token is the authorisation), and the API then acts for that company.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0002_2"
down_revision = "0004_5"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(f"""
create table invitations (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    org_id uuid not null,
    project_id uuid,
    kind text not null check (kind in ('email', 'link')),
    email citext,
    role role not null,
    token_hash bytea not null unique,
    max_uses int not null default 1 check (max_uses >= 1),
    uses int not null default 0,
    expires_at timestamptz not null,
    revoked_at timestamptz,
    revoked_by uuid references users(id) on delete set null,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now(),
    check (uses >= 0 and uses <= max_uses),
    check (kind = 'link' or (email is not null and max_uses = 1)),
    unique (company_id, id),
    foreign key (company_id, org_id) references organisations(company_id, id) on delete cascade,
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index invitations_company_org on invitations(company_id, org_id, created_at);

create table invitation_acceptances (
    invitation_id uuid not null,
    company_id uuid not null,
    user_id uuid not null references users(id) on delete cascade,
    at timestamptz not null default now(),
    primary key (invitation_id, user_id),
    foreign key (company_id, invitation_id) references invitations(company_id, id) on delete cascade
);

alter table invitations enable row level security;
create policy tenant_isolation on invitations
    using (company_id = {COMPANY}) with check (company_id = {COMPANY});
alter table invitation_acceptances enable row level security;
create policy tenant_isolation on invitation_acceptances
    using (company_id = {COMPANY}) with check (company_id = {COMPANY});

create function invitation_by_token_hash(h bytea)
    returns table (id uuid, company_id uuid)
    language sql stable security definer set search_path = public, pg_temp
as $$ select id, company_id from invitations where token_hash = h $$;

revoke all on function invitation_by_token_hash(bytea) from public;
grant execute on function invitation_by_token_hash(bytea) to {APP_ROLE};
grant select, insert, update on invitations to {APP_ROLE};
grant select, insert on invitation_acceptances to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("""
drop function if exists invitation_by_token_hash(bytea);
drop table if exists invitation_acceptances, invitations;
""")
