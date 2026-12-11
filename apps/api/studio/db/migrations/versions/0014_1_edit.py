# SPDX-License-Identifier: AGPL-3.0-or-later
"""edit-and-delivery part 1 (the design's `edit_0001`): timelines, versions, proxies, renders, delivery
presets, deliveries, outputs, checklist items and clip upscales

Revision ID: 0014_1
Revises: 0011_1
Create Date: 2026-12-11

Tenant tables with row-level security. `timeline_versions` is append-only: the app role may only INSERT and
SELECT it. Renders, deliveries and upscales are updated as their jobs run; company delivery presets may be
deleted. `takes.relation` gains `upscale` (an upscaled take is a new take with `parent_take_id` set).
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0014_1"
down_revision = "0011_1"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
TENANT = ("timelines", "timeline_versions", "media_proxies", "renders", "delivery_presets", "deliveries",
          "delivery_outputs", "delivery_check_items", "clip_upscales")
RELATIONS_OLD = "'pair', 'selects', 'retrim', 'punch_in', 'flip', 'reseed', 'reroll', 'region_edit'"
RELATIONS_NEW = RELATIONS_OLD + ", 'upscale'"


def upgrade() -> None:
    op.execute("""
create table timelines (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    name text not null default 'Main cut' check (length(name) between 1 and 200),
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    unique (company_id, project_id, name),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);

create table timeline_versions (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    timeline_id uuid not null,
    version int not null check (version >= 1),
    doc jsonb not null,
    based_on int,
    via text not null default 'editor'
        check (via in ('editor', 'copilot', 'mcp', 'assembly', 'restore', 'upscale')),
    note text not null default '',
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    unique (timeline_id, version),
    foreign key (company_id, timeline_id) references timelines(company_id, id) on delete cascade
);

create table media_proxies (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    asset_id uuid not null references assets(id) on delete cascade,
    kind text not null check (kind in ('proxy540', 'thumbs', 'waveform')),
    asset_ref uuid references assets(id) on delete set null,
    fps numeric(8, 4),
    duration_frames int check (duration_frames is null or duration_frames >= 0),
    data jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, asset_id, kind)
);

create table renders (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    timeline_id uuid not null,
    timeline_version_id uuid not null,
    version int not null,
    purpose text not null check (purpose in ('preview', 'master', 'delivery')),
    preset_key text,
    settings jsonb not null default '{}'::jsonb,
    state text not null default 'queued' check (state in ('queued', 'running', 'ready', 'failed')),
    job_id uuid references jobs(id) on delete set null,
    asset_id uuid references assets(id) on delete set null,
    duration_frames int,
    lufs_i numeric(6, 2),
    true_peak_db numeric(6, 2),
    silent boolean not null default false,
    clips jsonb not null default '[]'::jsonb,
    ffmpeg_cmd text,
    error text,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    finished_at timestamptz,
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, timeline_id) references timelines(company_id, id) on delete cascade,
    foreign key (company_id, timeline_version_id) references timeline_versions(company_id, id) on delete cascade
);
create index renders_timeline on renders(company_id, timeline_id, created_at desc);

create table delivery_presets (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    key text not null check (key ~ '^[a-z0-9][a-z0-9_]{0,63}$'),
    name text not null check (length(name) between 1 and 120),
    settings jsonb not null,
    builtin boolean not null default false check (not builtin),
    updated_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    unique (company_id, key)
);

create table deliveries (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    timeline_id uuid not null,
    timeline_version_id uuid not null,
    version int not null,
    state text not null default 'rendering' check (state in ('rendering', 'ready', 'done')),
    captions jsonb,
    done_by uuid references users(id) on delete set null,
    done_at timestamptz,
    override_reason text,
    open_items jsonb not null default '[]'::jsonb,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, timeline_id) references timelines(company_id, id) on delete cascade,
    foreign key (company_id, timeline_version_id) references timeline_versions(company_id, id) on delete cascade
);
create index deliveries_project on deliveries(company_id, project_id, created_at desc);

create table delivery_outputs (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    delivery_id uuid not null,
    preset_key text not null,
    preset jsonb not null,
    reframe jsonb not null default '{}'::jsonb,
    render_id uuid,
    client_review_deliverable_id uuid,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    unique (delivery_id, preset_key),
    foreign key (company_id, delivery_id) references deliveries(company_id, id) on delete cascade,
    foreign key (company_id, render_id) references renders(company_id, id) on delete set null (render_id)
);

create table delivery_check_items (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    delivery_id uuid not null,
    key text not null,
    kind text not null check (kind in ('auto', 'manual')),
    state text not null default 'open' check (state in ('pass', 'fail', 'open', 'ticked')),
    detail jsonb not null default '{}'::jsonb,
    ticked_by uuid references users(id) on delete set null,
    ticked_at timestamptz,
    unique (delivery_id, key),
    foreign key (company_id, delivery_id) references deliveries(company_id, id) on delete cascade
);

create table clip_upscales (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    timeline_id uuid not null,
    timeline_clip_id text not null,
    take_id uuid not null,
    take_version int not null,
    provider text not null,
    model text not null,
    factor int not null check (factor between 2 and 4),
    quote_id uuid references quotes(id) on delete set null,
    quote jsonb not null default '{}'::jsonb,
    accepted_by uuid references users(id) on delete set null,
    job_id uuid references jobs(id) on delete set null,
    state text not null default 'quoted' check (state in ('quoted', 'running', 'ready', 'failed', 'cancelled')),
    error text,
    result_take_id uuid references takes(id) on delete set null,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, timeline_id) references timelines(company_id, id) on delete cascade,
    foreign key (company_id, take_id) references takes(company_id, id) on delete cascade
);
""")
    op.execute(f"""
alter table takes drop constraint takes_relation_check;
alter table takes add constraint takes_relation_check check (relation in ({RELATIONS_NEW}));
alter table takes add constraint takes_upscale_parent check (relation <> 'upscale' or parent_take_id is not null);
""")
    for t in TENANT:
        op.execute(f"""
alter table {t} enable row level security;
create policy tenant_isolation on {t} using (company_id = {COMPANY}) with check (company_id = {COMPANY});
""")
    op.execute(f"""
grant select, insert on timeline_versions to {APP_ROLE};
grant select, insert, update on timelines, media_proxies, renders, deliveries, delivery_outputs,
    delivery_check_items, clip_upscales to {APP_ROLE};
grant select, insert, update, delete on delivery_presets to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute(f"""
drop table if exists clip_upscales;
drop table if exists delivery_check_items;
drop table if exists delivery_outputs;
drop table if exists deliveries;
drop table if exists delivery_presets;
drop table if exists renders;
drop table if exists media_proxies;
drop table if exists timeline_versions;
drop table if exists timelines;
alter table takes drop constraint if exists takes_upscale_parent;
update takes set relation = 'retrim' where relation = 'upscale';
alter table takes drop constraint takes_relation_check;
alter table takes add constraint takes_relation_check check (relation in ({RELATIONS_OLD}));
""")
