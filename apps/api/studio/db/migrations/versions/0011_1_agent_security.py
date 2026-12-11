# SPDX-License-Identifier: AGPL-3.0-or-later
"""agent-security part 1: agent audit log, limits, kill switches and settings

Revision ID: 0011_1
Revises: 0007_1
Create Date: 2026-12-11

Tenant tables (RLS): agent_calls, agent_limits, agent_switches, agent_settings. Job events gain the
`warning` kind (instructions found in untrusted content and ignored).
agent_calls is the append-only audit log of every agent action: the app role may only INSERT and SELECT
it (no UPDATE or DELETE grant), and it has no foreign keys besides the company, so records outlive the
jobs, people and tokens they name. Arguments are redacted before they are written (studio.secrets).
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0011_1"
down_revision = "0007_1"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
TENANT = ("agent_calls", "agent_limits", "agent_switches", "agent_settings")
DECISIONS = ("ran", "proposed", "confirmed", "dismissed", "refused_policy", "refused_permission",
             "rate_limited", "spend_limited", "paused", "fetch_refused", "secret_refused")


def upgrade() -> None:
    decisions = ", ".join(f"'{d}'" for d in DECISIONS)
    op.execute(f"""
create table agent_calls (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    project_id uuid,
    agent text not null,
    via text not null check (via in ('copilot', 'mcp', 'job', 'workflow', 'inline')),
    user_id uuid,
    token_id uuid,
    job_id uuid,
    proposal_id uuid,
    tool text,
    args jsonb not null default '{{}}'::jsonb,
    decision text not null check (decision in ({decisions})),
    reason text,
    status_code integer,
    duration_ms integer,
    trace_id uuid,
    at timestamptz not null default now()
);
create index agent_calls_company_at on agent_calls(company_id, at desc);
create index agent_calls_token_at on agent_calls(token_id, at desc) where token_id is not null;
create index agent_calls_agent_at on agent_calls(agent, at desc);
create index agent_calls_user_at on agent_calls(user_id, at desc) where user_id is not null;

create table agent_limits (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    scope text not null check (scope in ('token', 'copilot_user', 'agent')),
    ref text not null,
    calls_per_minute integer check (calls_per_minute is null or calls_per_minute >= 0),
    spend_usd_per_day numeric(12, 4) check (spend_usd_per_day is null or spend_usd_per_day >= 0),
    updated_by uuid references users(id) on delete set null,
    updated_at timestamptz not null default now(),
    unique (company_id, scope, ref)
);

create table agent_switches (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    agent text not null,
    paused boolean not null default false,
    note text not null default '',
    "by" uuid references users(id) on delete set null,
    at timestamptz not null default now(),
    unique (company_id, agent)
);

create table agent_settings (
    company_id uuid primary key references companies(id) on delete cascade,
    research_domains text[] not null default '{{}}',
    updated_by uuid references users(id) on delete set null,
    updated_at timestamptz not null default now()
);
""")
    for t in TENANT:
        op.execute(f"""
alter table {t} enable row level security;
create policy tenant_isolation on {t} using (company_id = {COMPANY}) with check (company_id = {COMPANY});
""")
    # Job warnings: a model call reported instructions it ignored inside untrusted content.
    op.execute("""
alter table job_events drop constraint job_events_kind_check;
alter table job_events add constraint job_events_kind_check
    check (kind in ('progress', 'state', 'text', 'voiced', 'warning'));
""")
    op.execute(f"""
grant select, insert on agent_calls to {APP_ROLE};
grant select, insert, update, delete on agent_limits, agent_switches, agent_settings to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("""
delete from job_events where kind = 'warning';
alter table job_events drop constraint job_events_kind_check;
alter table job_events add constraint job_events_kind_check
    check (kind in ('progress', 'state', 'text', 'voiced'));
drop table if exists agent_settings;
drop table if exists agent_switches;
drop table if exists agent_limits;
drop table if exists agent_calls;
""")
