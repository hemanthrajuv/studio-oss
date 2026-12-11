# SPDX-License-Identifier: AGPL-3.0-or-later
"""foundations: app role, accounts, tenancy, media, jobs, model calls, row-level security

Revision ID: 0001
Revises:
Create Date: 2026-12-10

Roles are cluster-wide and shared by the `studio` and `studio_test` databases, so the `studio_app`
role is created only when missing and is never dropped on downgrade (only this database's grants are).
"""
from alembic import op

from studio.config import APP_ROLE, get_settings

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TENANT_TABLES = ["organisations", "memberships", "projects", "assets", "jobs", "job_events", "model_calls"]
COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"

SCHEMA = """
create extension if not exists citext;

create table users (
    id uuid primary key default gen_random_uuid(),
    email citext not null unique,
    name text not null,
    password_hash text not null,
    created_at timestamptz not null default now()
);

create table companies (
    id uuid primary key default gen_random_uuid(),
    name text not null,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now()
);

create table organisations (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    name text not null,
    created_at timestamptz not null default now(),
    unique (company_id, id)
);

create table memberships (
    company_id uuid not null,
    org_id uuid not null,
    user_id uuid not null references users(id) on delete cascade,
    role text not null check (role in ('owner', 'member')),
    created_at timestamptz not null default now(),
    primary key (org_id, user_id),
    foreign key (company_id, org_id) references organisations(company_id, id) on delete cascade
);
create index memberships_user on memberships(user_id);
create index memberships_company on memberships(company_id);

create table sessions (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references users(id) on delete cascade,
    token_hash bytea not null unique,
    csrf_token text not null,
    active_company_id uuid references companies(id) on delete set null,
    active_org_id uuid references organisations(id) on delete set null,
    created_at timestamptz not null default now(),
    last_seen_at timestamptz not null default now(),
    expires_at timestamptz not null
);
create index sessions_user on sessions(user_id);

create table login_attempts (
    id bigserial primary key,
    email citext not null,
    at timestamptz not null default now()
);
create index login_attempts_email_at on login_attempts(email, at);

create table projects (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    org_id uuid not null,
    title text not null check (length(title) between 1 and 200),
    kind text not null default 'film',
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (company_id, id),
    foreign key (company_id, org_id) references organisations(company_id, id) on delete cascade
);
create index projects_company_org on projects(company_id, org_id);

create table assets (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    key text not null,
    filename text not null,
    content_type text not null,
    size bigint not null,
    sha256 text not null,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now(),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index assets_company_project on assets(company_id, project_id);

create table jobs (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    project_id uuid,
    kind text not null,
    pool text not null,
    state text not null default 'queued'
        check (state in ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    input jsonb not null default '{}'::jsonb,
    result jsonb,
    error text,
    attempts int not null default 0,
    max_attempts int not null default 3 check (max_attempts >= 1),
    run_after timestamptz not null default now(),
    lease_until timestamptz,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now(),
    started_at timestamptz,
    finished_at timestamptz,
    updated_at timestamptz not null default now(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index jobs_claim on jobs(pool, run_after, created_at) where state = 'queued';
create index jobs_lease on jobs(lease_until) where state = 'running';
create index jobs_company_project on jobs(company_id, project_id);

create table job_events (
    id bigserial primary key,
    company_id uuid not null,
    job_id uuid not null,
    at timestamptz not null default clock_timestamp(),
    kind text not null check (kind in ('progress', 'state', 'text')),
    payload jsonb not null default '{}'::jsonb,
    foreign key (company_id, job_id) references jobs(company_id, id) on delete cascade
);
create index job_events_job on job_events(job_id, id);

create table model_calls (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    project_id uuid,
    job_id uuid,
    feature text not null,
    model text not null,
    source text not null,
    input_chars int not null default 0,
    output_chars int not null default 0,
    cost_usd numeric(12, 6),
    duration_ms int not null default 0,
    ok boolean not null,
    error text,
    created_at timestamptz not null default now()
);
create index model_calls_company on model_calls(company_id, created_at);

-- Workers and the SSE stream wait on this channel instead of polling.
create function notify_job_event() returns trigger language plpgsql as $$
begin
    perform pg_notify('job_' || replace(new.job_id::text, '-', ''), new.id::text);
    return new;
end $$;
create trigger job_events_notify after insert on job_events
    for each row execute function notify_job_event();

-- Which companies a user belongs to, needed before a company is set (sign-in, org list).
create function user_companies(uid uuid) returns setof uuid
    language sql stable security definer set search_path = public, pg_temp
as $$ select distinct company_id from memberships where user_id = uid $$;

-- The one object a valid signed media URL names (the HMAC is the authorisation).
create function asset_for_media(aid uuid)
    returns table (company_id uuid, key text, content_type text, size bigint, filename text)
    language sql stable security definer set search_path = public, pg_temp
as $$ select company_id, key, content_type, size, filename from assets where id = aid $$;
"""


def _role_sql(password: str | None) -> str:
    pw = f" PASSWORD '{password.replace(chr(39), chr(39) * 2)}'" if password else ""
    return f"""
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        CREATE ROLE {APP_ROLE} LOGIN;
    END IF;
END $$;
ALTER ROLE {APP_ROLE} WITH LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE{pw};
"""


def upgrade() -> None:
    op.execute(_role_sql(get_settings().app_db_password))
    op.execute(SCHEMA)

    op.execute("alter table companies enable row level security")
    op.execute(f"create policy tenant_isolation on companies using (id = {COMPANY}) with check (id = {COMPANY})")
    for t in TENANT_TABLES:
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} "
                   f"using (company_id = {COMPANY}) with check (company_id = {COMPANY})")

    op.execute(f"""
DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO {APP_ROLE}', current_database()); END $$;
grant usage on schema public to {APP_ROLE};
grant select, insert, update, delete on all tables in schema public to {APP_ROLE};
revoke all on alembic_version from {APP_ROLE};
grant usage, select on all sequences in schema public to {APP_ROLE};
revoke all on function user_companies(uuid) from public;
revoke all on function asset_for_media(uuid) from public;
grant execute on function user_companies(uuid) to {APP_ROLE};
grant execute on function asset_for_media(uuid) to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("""
drop function if exists asset_for_media(uuid);
drop function if exists user_companies(uuid);
drop table if exists model_calls, job_events, jobs, assets, projects, login_attempts, sessions,
    memberships, organisations, companies, users cascade;
drop function if exists notify_job_event();
""")
    op.execute(f"""
DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        EXECUTE format('REVOKE ALL ON DATABASE %I FROM {APP_ROLE}', current_database());
        REVOKE ALL ON SCHEMA public FROM {APP_ROLE};
    END IF;
END $$;
""")
