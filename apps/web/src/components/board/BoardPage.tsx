// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import Link from "next/link";
import {
  closestCorners,
  DndContext,
  DragOverlay,
  KeyboardSensor,
  PointerSensor,
  useDroppable,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragOverEvent,
  type DragStartEvent,
} from "@dnd-kit/core";
import { arrayMove, SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { EmptyState } from "@/components/EmptyState";
import { Input } from "@/components/Input";
import { useToast } from "@/components/Toast";
import { api } from "@/lib/api/client";
import type { Stage, Task } from "@/lib/api/board";
import { initials } from "@/lib/people";
import { gateLabel, isOverdue, pid, shortDay, STATUS_LABEL } from "@/lib/projects";
import { isTeam, useSession } from "@/lib/session/SessionProvider";
import { useProject } from "./ProjectShell";
import { TaskDrawer } from "./TaskDrawer";
import { BoardWorkflows } from "@/components/workflows/BoardWorkflows"; // workflows 4.7

type Columns = Record<string, string[]>; // stage id -> task ids in order

function columnsOf(stages: Stage[], tasks: Task[]): Columns {
  const cols: Columns = Object.fromEntries(stages.map((s) => [s.id, [] as string[]]));
  for (const t of [...tasks].sort((a, b) => a.position - b.position)) (cols[t.stage_id] ??= []).push(t.id);
  return cols;
}

function findColumn(cols: Columns, id: string): string | undefined {
  if (id in cols) return id;
  return Object.keys(cols).find((k) => cols[k].includes(id));
}

function Card({ task, team, onOpen }: { task: Task; team: boolean; onOpen: () => void }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: task.id });
  return (
    <button
      ref={setNodeRef}
      type="button"
      className={isDragging ? "kcard dragging" : "kcard"}
      style={{ transform: CSS.Transform.toString(transform), transition }}
      data-testid="task-card"
      data-task={task.id}
      onClick={onOpen}
      {...attributes}
      {...listeners}
    >
      <CardBody task={task} team={team} />
    </button>
  );
}

function CardBody({ task, team }: { task: Task; team: boolean }) {
  return (
    <>
      <b>{task.title}</b>
      <span className="row">
        <span>
          {team && task.assignee_name && <span className="av" title={task.assignee_name}>{initials(task.assignee_name)}</span>}
          {STATUS_LABEL[task.status]}
        </span>
        {task.due_on && <span className={isOverdue(task.due_on) && task.status !== "done" ? "err" : undefined}>due {shortDay(task.due_on)}</span>}
      </span>
      {task.link_title && <span className="pill" style={{ marginTop: 6 }}>{task.link_title}</span>}
      {task.blocked && task.blocked_by && <span className="blockedby">waits for {task.blocked_by}</span>}
    </>
  );
}

function Column({
  stage,
  ids,
  tasks,
  team,
  onOpen,
  onAdd,
}: {
  stage: Stage;
  ids: string[];
  tasks: Map<string, Task>;
  team: boolean;
  onOpen: (t: Task) => void;
  onAdd: (stageId: string, title: string) => Promise<void>;
}) {
  const { setNodeRef, isOver } = useDroppable({ id: stage.id });
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const add = async (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    setBusy(true);
    try {
      await onAdd(stage.id, title.trim());
      setTitle("");
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className={isOver ? "kcol over" : "kcol"} aria-label={stage.name} data-testid="board-column" data-stage={stage.id}>
      <h4>
        {stage.name}
        <span>{ids.length}</span>
      </h4>
      <p className={stage.state === "passed" ? "gatehint passed" : "gatehint"}>
        {stage.locked && stage.waiting_for ? `waits for ${stage.waiting_for}` : stage.gate ? `${gateLabel(stage.gate)}${stage.state === "passed" ? " ✓" : ""}` : " "}
      </p>
      <SortableContext items={ids} strategy={verticalListSortingStrategy}>
        <div className="cards" ref={setNodeRef}>
          {ids.map((id) => {
            const t = tasks.get(id);
            return t ? <Card key={id} task={t} team={team} onOpen={() => onOpen(t)} /> : null;
          })}
        </div>
      </SortableContext>
      <form className="addtask" onSubmit={add}>
        <Input aria-label={`New task in ${stage.name}`} placeholder="Add a task" value={title} onChange={(e) => setTitle(e.target.value)} disabled={busy} />
      </form>
    </section>
  );
}

/** One column per stage; cards are dragged between columns and within them. */
export function BoardPage() {
  const { project, stages } = useProject();
  const { me } = useSession();
  const team = isTeam(me);
  const say = useToast();
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [cols, setCols] = useState<Columns>({});
  const [dragging, setDragging] = useState<string | null>(null);
  const [open, setOpen] = useState<Task | null>(null);
  const base = `/projects/${pid(project.id)}`;

  const load = useCallback(async () => {
    try {
      setTasks(await api.get<Task[]>(`${base}/tasks`));
    } catch (e) {
      setTasks([]);
      say(e instanceof Error ? e.message : "Could not load tasks.", { bad: true });
    }
  }, [base, say]);

  useEffect(() => {
    void load();
    const onFocus = () => void load();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [load]);

  useEffect(() => {
    if (stages && tasks) setCols(columnsOf(stages, tasks));
  }, [stages, tasks]);

  const byId = useMemo(() => new Map((tasks ?? []).map((t) => [t.id, t])), [tasks]);
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const onDragStart = (e: DragStartEvent) => setDragging(String(e.active.id));

  // Move the card into the hovered column as it goes, so the drop position is visible.
  const onDragOver = (e: DragOverEvent) => {
    const active = String(e.active.id);
    const over = e.over ? String(e.over.id) : null;
    if (!over) return;
    setCols((c) => {
      const from = findColumn(c, active);
      const to = findColumn(c, over);
      if (!from || !to || from === to) return c;
      const target = [...c[to]];
      const at = over in c ? target.length : Math.max(0, target.indexOf(over));
      target.splice(at, 0, active);
      return { ...c, [from]: c[from].filter((x) => x !== active), [to]: target };
    });
  };

  const onDragEnd = async (e: DragEndEvent) => {
    setDragging(null);
    const active = String(e.active.id);
    const over = e.over ? String(e.over.id) : null;
    const task = byId.get(active);
    if (!over || !task) return;
    let next = cols;
    const col = findColumn(cols, active);
    const overCol = findColumn(cols, over);
    if (!col || !overCol) return;
    if (col === overCol && !(over in cols) && over !== active) {
      next = { ...cols, [col]: arrayMove(cols[col], cols[col].indexOf(active), cols[col].indexOf(over)) };
      setCols(next);
    }
    const list = next[col];
    const i = list.indexOf(active);
    // The API names neighbours by where they end up: before_id is the card directly above, after_id the one below.
    const before = i > 0 ? list[i - 1] : null;
    const after = i < list.length - 1 ? list[i + 1] : null;
    if (col === task.stage_id && before === prevOf(task) && after === nextOf(task)) return;
    try {
      const saved = await api.post<Task>(`/tasks/${pid(active)}/move`, { stage_id: col, before_id: before, after_id: after });
      setTasks((ts) => (ts ?? []).map((t) => (t.id === saved.id ? saved : t)));
      const s = stages?.find((x) => x.id === col);
      if (s && col !== task.stage_id) say(`Moved to ${s.name}.`);
    } catch (err) {
      say(err instanceof Error ? err.message : "Could not move the task.", { bad: true });
      await load();
    }
  };

  function prevOf(t: Task): string | null {
    const same = (tasks ?? []).filter((x) => x.stage_id === t.stage_id).sort((a, b) => a.position - b.position);
    const i = same.findIndex((x) => x.id === t.id);
    return i > 0 ? same[i - 1].id : null;
  }
  function nextOf(t: Task): string | null {
    const same = (tasks ?? []).filter((x) => x.stage_id === t.stage_id).sort((a, b) => a.position - b.position);
    const i = same.findIndex((x) => x.id === t.id);
    return i >= 0 && i < same.length - 1 ? same[i + 1].id : null;
  }

  const add = async (stageId: string, title: string) => {
    try {
      const t = await api.post<Task>(`${base}/tasks`, { title, stage_id: stageId });
      setTasks((ts) => [...(ts ?? []), t]);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not add the task.", { bad: true });
    }
  };

  const onSaved = (t: Task | null, removedId?: string) => {
    if (removedId) setTasks((ts) => (ts ?? []).filter((x) => x.id !== removedId));
    if (t) setTasks((ts) => (ts ?? []).map((x) => (x.id === t.id ? t : x)));
    setOpen(t);
  };

  if (!stages || !tasks) return <div className="wide" aria-busy="true" />;

  return (
    <div className="wide">
      <h2 className="sec">Board</h2>
      <p className="lede2">
        One column per stage. Drag a card when the work moves on; a card in a stage whose gate has not passed waits for it.
        {" "}
        <Link href="/tasks">My tasks</Link>
      </p>
      <BoardWorkflows projectId={pid(project.id)} />
      {stages.length === 0 ? (
        <EmptyState>This project has no stages yet.</EmptyState>
      ) : (
        <DndContext sensors={sensors} collisionDetection={closestCorners} onDragStart={onDragStart} onDragOver={onDragOver} onDragEnd={onDragEnd} onDragCancel={() => { setDragging(null); setCols(columnsOf(stages, tasks)); }}>
          <div className="kanban" data-testid="board">
            {stages.map((s) => (
              <Column key={s.id} stage={s} ids={cols[s.id] ?? []} tasks={byId} team={team} onOpen={setOpen} onAdd={add} />
            ))}
          </div>
          <DragOverlay>
            {dragging && byId.get(dragging) ? (
              <div className="kcard">
                <CardBody task={byId.get(dragging)!} team={team} />
              </div>
            ) : null}
          </DragOverlay>
        </DndContext>
      )}
      {open && <TaskDrawer key={open.id} task={open} stages={stages} onClose={() => setOpen(null)} onSaved={onSaved} />}
    </div>
  );
}
