# SPDX-License-Identifier: AGPL-3.0-or-later
"""projects-and-board part 1: house templates, project stages, projects.template_key/due_on/settings

Revision ID: 0003_1
Revises: 0002_1
Create Date: 2026-12-10

Existing projects get the short film stages (empty checklists) so every project has stages.
`projects.settings` holds template defaults such as the episode's runtime (design: "default runtime 22
min in project settings").
"""
import json

from alembic import op
from sqlalchemy import text

from studio.config import APP_ROLE

revision = "0003_1"
down_revision = "0002_1"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
KINDS = ("premise", "script", "breakdown", "preproduction", "music",
         "references", "generation", "review", "edit", "delivery")
# The short film stages as of this migration (a copy, so later template edits never change history).
SHORT_FILM = [
    ("premise", "Premise", "Gate A", "director"), ("script", "Script", "Gate B", "director"),
    ("breakdown", "Breakdown", "Gate C", "director"), ("preproduction", "Pre-production", None, None),
    ("references", "References", "Gate D", "director"), ("generation", "Generation", None, None),
    ("review", "Review", "Sign-off", "director"), ("edit", "Edit", "Picture lock", "director"),
    ("delivery", "Delivery", "Sign-off", "producer"),
]


def upgrade() -> None:
    kinds = ", ".join(f"'{k}'" for k in KINDS)
    op.execute(f"""
alter table projects add column template_key text;
alter table projects add column due_on date;
alter table projects add column settings jsonb not null default '{{}}'::jsonb;

create table project_templates (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    name text not null check (length(name) between 1 and 120),
    description text not null default '',
    stages jsonb not null check (jsonb_typeof(stages) = 'array'),
    settings jsonb not null default '{{}}'::jsonb,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
create index project_templates_company on project_templates(company_id);

create table project_stages (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    kind text not null check (kind in ({kinds})),
    name text not null check (length(name) between 1 and 80),
    position int not null,
    gate text check (gate is null or length(gate) between 1 and 40),
    approver_role role,
    approver_user_id uuid references users(id) on delete set null,
    checklist jsonb not null default '[]'::jsonb check (jsonb_typeof(checklist) = 'array'),
    created_at timestamptz not null default now(),
    removed_at timestamptz,
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index project_stages_project on project_stages(company_id, project_id, position);
""")
    for t in ("project_templates", "project_stages"):
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} "
                   f"using (company_id = {COMPANY}) with check (company_id = {COMPANY})")
        op.execute(f"grant select, insert, update, delete on {t} to {APP_ROLE}")

    # Data migration (as the owner role, which bypasses row-level security).
    op.execute("update projects set template_key = 'short-film' where template_key is null")
    stmt = text("""
insert into project_stages (company_id, project_id, kind, name, position, gate, approver_role)
select p.company_id, p.id, s.kind, s.name, s.position, s.gate, s.approver::role
from projects p
cross join jsonb_to_recordset(cast(:stages as jsonb))
    as s(kind text, name text, position int, gate text, approver text)
""")
    stages = [{"kind": k, "name": n, "position": i, "gate": g, "approver": a}
              for i, (k, n, g, a) in enumerate(SHORT_FILM)]
    op.get_bind().execute(stmt, {"stages": json.dumps(stages)})


def downgrade() -> None:
    op.execute("""
drop table if exists project_stages;
drop table if exists project_templates;
alter table projects drop column if exists settings;
alter table projects drop column if exists due_on;
alter table projects drop column if exists template_key;
""")
