# SPDX-License-Identifier: AGPL-3.0-or-later
"""projects-and-board part 4: tasks, notifications and users.task_emails

Revision ID: 0003_4
Revises: 0006_1
Create Date: 2026-12-10

Tasks are soft-deleted (`deleted_at`) so activity entries about them keep resolving. A notification
belongs to one person in one workspace, so the bell lists the active workspace's notifications.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0003_4"
down_revision = "0006_1"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"


def upgrade() -> None:
    op.execute("""
alter table users add column task_emails boolean not null default true;

create table tasks (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    stage_id uuid not null,
    title text not null check (length(title) between 1 and 200),
    notes text not null default '',
    status text not null default 'todo' check (status in ('todo', 'doing', 'review', 'done')),
    assignee_id uuid references users(id) on delete set null,
    assigned_by uuid references users(id) on delete set null,
    due_on date,
    link_type text,
    link_id uuid,
    position numeric not null,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    done_at timestamptz,
    deleted_at timestamptz,
    check ((link_type is null) = (link_id is null)),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, stage_id) references project_stages(company_id, id)
);
create index tasks_board on tasks(company_id, project_id, stage_id, position) where deleted_at is null;
create index tasks_assignee on tasks(company_id, assignee_id, due_on) where deleted_at is null and status <> 'done';

create table notifications (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    user_id uuid not null references users(id) on delete cascade,
    kind text not null,
    text text not null,
    link text,
    project_id uuid,
    created_at timestamptz not null default now(),
    read_at timestamptz,
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index notifications_user on notifications(company_id, user_id, created_at desc);
create index notifications_unread on notifications(company_id, user_id) where read_at is null;
""")
    for t in ("tasks", "notifications"):
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} "
                   f"using (company_id = {COMPANY}) with check (company_id = {COMPANY})")
        op.execute(f"grant select, insert, update, delete on {t} to {APP_ROLE}")


def downgrade() -> None:
    op.execute("""
drop table if exists notifications;
drop table if exists tasks;
alter table users drop column if exists task_emails;
""")
