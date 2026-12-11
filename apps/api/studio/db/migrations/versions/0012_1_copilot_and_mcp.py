# SPDX-License-Identifier: AGPL-3.0-or-later
"""copilot-and-mcp part 1: API tokens, copilot threads, messages and actions

Revision ID: 0012_1
Revises: 0014_1
Create Date: 2026-12-11

Tenant tables (RLS): api_tokens, copilot_threads, copilot_messages, copilot_actions. `agent_calls` already
exists (agent-security 0011_1) and is reused for every dispatched agent call.

`api_token_lookup(hash)` is a SECURITY DEFINER function: a bearer request names no company before its token
is found, so the lookup has to see every workspace's tokens. It returns only a live token (not revoked, not
expired) and nothing but the columns authentication needs. Tokens are never deleted by the app role
(revocation is an update), so their audit rows keep naming them.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0012_1"
down_revision = "0014_1"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
TENANT = ("api_tokens", "copilot_threads", "copilot_messages", "copilot_actions")
ACTION_STATUSES = ("proposed", "done", "refused", "dismissed", "expired", "needs_reconfirm")
TOOL_KINDS = ("read", "write", "delete", "approve", "reject", "gate", "spend")


def upgrade() -> None:
    statuses = ", ".join(f"'{s}'" for s in ACTION_STATUSES)
    kinds = ", ".join(f"'{k}'" for k in TOOL_KINDS)
    op.execute(f"""
create table api_tokens (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    user_id uuid not null references users(id) on delete cascade,
    name text not null check (length(name) between 1 and 80),
    prefix text not null,
    token_hash bytea not null unique,
    scopes text[] not null check (cardinality(scopes) > 0
        and scopes <@ array['read', 'write', 'generate', 'review']::text[]),
    project_id uuid references projects(id) on delete cascade,
    created_at timestamptz not null default now(),
    last_used_at timestamptz,
    expires_at timestamptz,
    revoked_at timestamptz,
    revoked_by uuid references users(id) on delete set null
);
create index api_tokens_user on api_tokens(company_id, user_id, created_at desc);

create table copilot_threads (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    project_id uuid references projects(id) on delete cascade,
    user_id uuid not null references users(id) on delete cascade,
    created_at timestamptz not null default now()
);
create index copilot_threads_user on copilot_threads(company_id, user_id, created_at desc);

create table copilot_messages (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    thread_id uuid not null references copilot_threads(id) on delete cascade,
    role text not null check (role in ('user', 'assistant')),
    text text not null default '',
    page jsonb not null default '{{}}'::jsonb,
    citations jsonb not null default '[]'::jsonb,
    job_id uuid references jobs(id) on delete set null,
    created_at timestamptz not null default now()
);
create index copilot_messages_thread on copilot_messages(thread_id, created_at);

create table copilot_actions (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    thread_id uuid not null references copilot_threads(id) on delete cascade,
    message_id uuid references copilot_messages(id) on delete cascade,
    user_id uuid not null references users(id) on delete cascade,
    tool text not null,
    args jsonb not null default '{{}}'::jsonb,
    summary text not null,
    kind text not null check (kind in ({kinds})),
    quote_id uuid,
    quote jsonb,
    status text not null default 'proposed' check (status in ({statuses})),
    result_status integer,
    result jsonb,
    confirmed_at timestamptz,
    created_at timestamptz not null default now(),
    expires_at timestamptz not null default now() + interval '10 minutes'
);
create index copilot_actions_thread on copilot_actions(thread_id, created_at);

-- The live token for a hash, before any company is known (bearer authentication).
create function api_token_lookup(h bytea)
    returns table (id uuid, company_id uuid, user_id uuid, name text, scopes text[], project_id uuid,
                   token_hash bytea, last_used_at timestamptz)
    language sql stable security definer set search_path = public, pg_temp
as $$ select id, company_id, user_id, name, scopes, project_id, token_hash, last_used_at from api_tokens
      where token_hash = h and revoked_at is null and (expires_at is null or expires_at > now()) $$;
revoke all on function api_token_lookup(bytea) from public;
grant execute on function api_token_lookup(bytea) to {APP_ROLE};
""")
    for t in TENANT:
        op.execute(f"""
alter table {t} enable row level security;
create policy tenant_isolation on {t} using (company_id = {COMPANY}) with check (company_id = {COMPANY});
""")
    op.execute(f"""
grant select, insert, update on api_tokens, copilot_threads, copilot_messages, copilot_actions to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("""
drop function if exists api_token_lookup(bytea);
drop table if exists copilot_actions;
drop table if exists copilot_messages;
drop table if exists copilot_threads;
drop table if exists api_tokens;
""")
