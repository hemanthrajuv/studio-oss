# SPDX-License-Identifier: AGPL-3.0-or-later
"""takes-and-edits part 1: takes, selects, batch edits, voices, audio clips, blocking runs, vendor prices

Revision ID: 0007_1
Revises: 0008_1
Create Date: 2026-12-11

Tenant tables with row-level security. Takes, voices, audio clips and blocking runs are never deleted by
the app (every derived output is a new row linked to its source); `take_selects` (working ranges) and
`vendor_prices` (a price cache) may be. New columns: `shots.chosen_take_id` gets its foreign key,
`shots.insert_for_take_id`, `insert_range`, `saved_by`, `reroll_count`; `keyframes.source_take_id`,
`batch_edit_id`; `character_locks.one_sided_features`. The `video_region_edit` step value is already in
generation-core's `model_settings` check (0006_1), so nothing changes there.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0007_1"
down_revision = "0008_1"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
TENANT = ("take_pairs", "takes", "take_selects", "batch_edits", "voices", "voice_lines", "audio_clips",
          "blocking_runs", "vendor_prices")
RELATIONS = ("'pair', 'selects', 'retrim', 'punch_in', 'flip', 'reseed', 'reroll', 'region_edit'")


def upgrade() -> None:
    op.execute(f"""
create table take_pairs (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    shot_id uuid not null,
    keyframe_id uuid not null,
    pair_type text not null check (pair_type in ('selects', 'take_whole')),
    tier text not null default 'draft' check (tier in ('draft', 'final')),
    quote_id uuid references quotes(id) on delete set null,
    state text not null default 'quoted' check (state in ('quoted', 'running', 'ready', 'failed', 'cancelled')),
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, shot_id) references shots(company_id, id) on delete cascade,
    foreign key (company_id, keyframe_id) references keyframes(company_id, id)
);
create index take_pairs_shot on take_pairs(company_id, shot_id, created_at);

create table takes (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    shot_id uuid not null,
    pair_id uuid,
    slot text check (slot in ('A', 'B')),
    n int not null default 1 check (n >= 1),
    tier text not null default 'draft' check (tier in ('draft', 'final')),
    relation text not null default 'pair' check (relation in ({RELATIONS})),
    parent_take_id uuid,
    keyframe_id uuid,
    media_id uuid references assets(id) on delete set null,
    duration_s numeric(10, 4),
    fps numeric(8, 4),
    width int,
    height int,
    motion_prompt_typed text not null default '',
    motion_prompt_sent text not null default '',
    prompt_parts jsonb not null default '[]'::jsonb,
    chips jsonb not null default '[]'::jsonb,
    "references" jsonb not null default '[]'::jsonb,
    model_id text not null,
    provider_id text not null,
    seed bigint,
    settings jsonb not null default '{{}}'::jsonb,
    quote_id uuid references quotes(id) on delete set null,
    run_id uuid references generation_runs(id) on delete set null,
    licence_ack jsonb,
    prompt_version_id uuid,
    ops jsonb not null default '{{}}'::jsonb,
    state text not null default 'queued' check (state in ('queued', 'running', 'ready', 'failed', 'cancelled')),
    error text,
    warnings jsonb not null default '[]'::jsonb,
    needs_look boolean not null default false,
    needs_look_reasons jsonb not null default '[]'::jsonb,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    check (slot is null or pair_id is not null),
    check (relation <> 'pair' or slot is not null),
    check (relation not in ('retrim', 'punch_in', 'flip', 'region_edit') or parent_take_id is not null),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, shot_id) references shots(company_id, id) on delete cascade,
    foreign key (company_id, pair_id) references take_pairs(company_id, id),
    foreign key (company_id, parent_take_id) references takes(company_id, id),
    foreign key (company_id, keyframe_id) references keyframes(company_id, id)
);
create index takes_shot on takes(company_id, shot_id, created_at);
create index takes_keyframe on takes(company_id, keyframe_id);
create index takes_parent on takes(company_id, parent_take_id);

create table take_selects (
    company_id uuid not null,
    pair_id uuid not null,
    idx int not null check (idx >= 0),
    take_id uuid not null,
    in_s numeric(10, 4) not null check (in_s >= 0),
    out_s numeric(10, 4) not null,
    primary key (pair_id, idx),
    check (out_s > in_s),
    foreign key (company_id, pair_id) references take_pairs(company_id, id) on delete cascade,
    foreign key (company_id, take_id) references takes(company_id, id) on delete cascade
);

create table batch_edits (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    instruction text not null check (length(instruction) between 1 and 2000),
    model_id text not null,
    quote_id uuid references quotes(id) on delete set null,
    item_count int not null check (item_count >= 1),
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);

create table voices (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    character_asset_id uuid not null,
    n int not null default 1 check (n >= 1),
    description text not null default '',
    model_id text,
    reference_media_id uuid references assets(id) on delete set null,
    candidates jsonb not null default '[]'::jsonb,
    state text not null default 'draft' check (state in ('draft', 'designing', 'kept', 'superseded')),
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    unique (company_id, project_id, character_asset_id, n),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, character_asset_id) references library_assets(company_id, id)
);

create table voice_lines (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    character_asset_id uuid,
    beat_element_id uuid,
    scene_key text,
    beat_key text,
    text text not null default '',
    direction text not null default '',
    position int not null default 0,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, character_asset_id) references library_assets(company_id, id) on delete set null (character_asset_id),
    foreign key (company_id, beat_element_id) references breakdown_elements(company_id, id) on delete set null (beat_element_id)
);
create index voice_lines_project on voice_lines(company_id, project_id, position);

create table audio_clips (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    kind text not null check (kind in ('voice', 'music')),
    voice_id uuid,
    line_id uuid,
    cue_key text,
    media_id uuid references assets(id) on delete set null,
    duration_s numeric(10, 4),
    placement jsonb not null default '{{}}'::jsonb,
    prompt_sent text not null default '',
    model_id text not null,
    provider_id text not null,
    seed bigint,
    settings jsonb not null default '{{}}'::jsonb,
    quote_id uuid references quotes(id) on delete set null,
    run_id uuid references generation_runs(id) on delete set null,
    parent_clip_id uuid,
    chosen boolean not null default false,
    state text not null default 'queued' check (state in ('queued', 'running', 'ready', 'failed', 'cancelled')),
    error text,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, voice_id) references voices(company_id, id),
    foreign key (company_id, line_id) references voice_lines(company_id, id),
    foreign key (company_id, parent_clip_id) references audio_clips(company_id, id)
);
create index audio_clips_project on audio_clips(company_id, project_id, created_at);

create table blocking_runs (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    shot_id uuid not null,
    n int not null check (n >= 1),
    script text not null default '',
    notes text not null default '',
    parent_run_id uuid,
    note text not null default '',
    origin text not null default 'model' check (origin in ('model', 'you')),
    state text not null default 'drafting'
        check (state in ('drafting', 'scripted', 'refused', 'rendering', 'rendered', 'failed')),
    error text,
    problems jsonb not null default '[]'::jsonb,
    output_media_ids uuid[] not null default '{{}}',
    reference_id uuid,
    render_kind text not null default 'still' check (render_kind in ('still', 'animatic')),
    limits jsonb not null default '{{}}'::jsonb,
    job_id uuid references jobs(id) on delete set null,
    model_call_id uuid,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    finished_at timestamptz,
    unique (company_id, id),
    unique (company_id, shot_id, n),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, shot_id) references shots(company_id, id) on delete cascade,
    foreign key (company_id, parent_run_id) references blocking_runs(company_id, id),
    foreign key (company_id, reference_id) references shot_references(company_id, id) on delete set null (reference_id)
);

create table vendor_prices (
    company_id uuid not null,
    provider_id text not null,
    model_id text not null,
    unit text not null,
    unit_price numeric(14, 6) not null check (unit_price >= 0),
    currency text not null default 'USD',
    fetched_at timestamptz not null default now(),
    primary key (company_id, provider_id, model_id),
    foreign key (company_id) references companies(id) on delete cascade
);

alter table shots add constraint shots_chosen_take_fk
    foreign key (chosen_take_id) references takes(id) on delete set null;
alter table shots add column insert_for_take_id uuid references takes(id) on delete set null;
alter table shots add column insert_range jsonb;
alter table shots add column saved_by jsonb not null default '[]'::jsonb;
alter table shots add column reroll_count int not null default 0 check (reroll_count >= 0);

alter table keyframes add column source_take_id uuid references takes(id) on delete set null;
alter table keyframes add column batch_edit_id uuid references batch_edits(id) on delete set null;

alter table character_locks add column one_sided_features text[] not null default '{{}}';
""")
    for t in TENANT:
        op.execute(f"""
alter table {t} enable row level security;
create policy tenant_isolation on {t} using (company_id = {COMPANY}) with check (company_id = {COMPANY});
""")
    op.execute(f"""
grant select, insert, update on take_pairs, takes, batch_edits, voices, voice_lines, audio_clips,
    blocking_runs to {APP_ROLE};
grant select, insert, update, delete on take_selects, vendor_prices to {APP_ROLE};
grant delete on voice_lines to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("""
alter table character_locks drop column if exists one_sided_features;
alter table keyframes drop column if exists batch_edit_id;
alter table keyframes drop column if exists source_take_id;
alter table shots drop column if exists reroll_count;
alter table shots drop column if exists saved_by;
alter table shots drop column if exists insert_range;
alter table shots drop column if exists insert_for_take_id;
alter table shots drop constraint if exists shots_chosen_take_fk;
update shots set chosen_take_id = null where chosen_take_id is not null;
drop table if exists vendor_prices;
drop table if exists blocking_runs;
drop table if exists audio_clips;
drop table if exists voice_lines;
drop table if exists voices;
drop table if exists batch_edits;
drop table if exists take_selects;
drop table if exists takes;
drop table if exists take_pairs;
""")
