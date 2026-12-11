// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import Link from "next/link";
import { useEffect, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/Button";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { useToast } from "@/components/Toast";
import { api } from "@/lib/api/client";
import type { Stage, Task, TaskStatusValue } from "@/lib/api/board";
import type { Member } from "@/lib/api/types";
import { roleLabel } from "@/lib/people";
import { gateLabel, pid, STATUS_LABEL } from "@/lib/projects";
import { isTeam, useSession } from "@/lib/session/SessionProvider";

/**
 * A task's details: title, stage, status, due date, notes and its linked item; assignee and the stage's
 * gate approver only in team mode (a solo maker's tasks are simply theirs, and the owner passes every gate).
 */
export function TaskDrawer({
  task,
  stages,
  onClose,
  onSaved,
}: {
  task: Task;
  stages: Stage[];
  onClose: () => void;
  onSaved: (t: Task | null, removedId?: string) => void;
}) {
  const { me } = useSession();
  const team = isTeam(me);
  const say = useToast();
  const id = useId();
  const [title, setTitle] = useState(task.title);
  const [status, setStatus] = useState<TaskStatusValue>(task.status);
  const [stageId, setStageId] = useState(task.stage_id);
  const gateStage = stages.find((s) => s.id === stageId);
  const [due, setDue] = useState(task.due_on ?? "");
  const [notes, setNotes] = useState(task.notes ?? "");
  const [assignee, setAssignee] = useState(task.assignee_id ?? "");
  const [members, setMembers] = useState<Member[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!team) return;
    api.get<Member[]>("/members").then(setMembers, () => setMembers([]));
  }, [team]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim()) {
      setError("A task needs a title.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      let t = task;
      if (stageId !== task.stage_id) t = await api.post<Task>(`/tasks/${pid(task.id)}/move`, { stage_id: stageId, after_id: null, before_id: null });
      const patch: Record<string, unknown> = {};
      if (title.trim() !== task.title) patch.title = title.trim();
      if ((notes || null) !== (task.notes || null)) patch.notes = notes || null;
      if ((due || null) !== (task.due_on || null)) patch.due_on = due || null;
      if (status !== task.status) patch.status = status;
      if (team && (assignee || null) !== (task.assignee_id || null)) patch.assignee_id = assignee || null;
      if (Object.keys(patch).length) t = await api.patch<Task>(`/tasks/${pid(task.id)}`, patch);
      onSaved(t);
      say("Task saved.");
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the task.");
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    try {
      await api.del(`/tasks/${pid(task.id)}`);
      say("Task deleted.");
      onSaved(null, task.id);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete the task.");
      setBusy(false);
    }
  };

  return (
    <aside className="drawer" role="dialog" aria-label="Task" data-testid="task-drawer">
      <Button className="close" variant="quiet" size="small" onClick={onClose} aria-label="Close">
        ✕
      </Button>
      <h2>Task</h2>
      <form onSubmit={save} noValidate>
        <Field label="Title" htmlFor={`${id}-title`}>
          <Input id={`${id}-title`} value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />
        </Field>
        <Field label="Stage" htmlFor={`${id}-stage`}>
          <select id={`${id}-stage`} value={stageId} onChange={(e) => setStageId(e.target.value)}>
            {stages.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Status" htmlFor={`${id}-status`} hint={task.blocked && task.blocked_by ? `Waits for ${task.blocked_by}: it cannot start until that gate passes.` : undefined}>
          <select id={`${id}-status`} value={status} onChange={(e) => setStatus(e.target.value as TaskStatusValue)}>
            {(Object.keys(STATUS_LABEL) as TaskStatusValue[]).map((k) => (
              <option key={k} value={k}>
                {STATUS_LABEL[k]}
              </option>
            ))}
          </select>
        </Field>
        {team && (
          <Field label="Assignee" htmlFor={`${id}-who`}>
            <select id={`${id}-who`} value={assignee} onChange={(e) => setAssignee(e.target.value)}>
              <option value="">Nobody yet</option>
              {task.assignee_id && !members?.some((m) => m.user_id === task.assignee_id) && (
                <option value={task.assignee_id}>{task.assignee_name ?? "Current assignee"}</option>
              )}
              {(members ?? []).map((m) => (
                <option key={m.user_id} value={m.user_id}>
                  {m.name}
                </option>
              ))}
            </select>
          </Field>
        )}
        {team && gateStage?.gate && (
          // Who passes the gate this task's stage ends in; set per stage in the Stages editor.
          <p className="hint" data-testid="task-approver">
            {gateLabel(gateStage.gate)} approver:{" "}
            {gateStage.approver_name ?? (gateStage.approver_role ? roleLabel(gateStage.approver_role) : "the owner")}
          </p>
        )}
        <Field label="Due" htmlFor={`${id}-due`}>
          <Input id={`${id}-due`} type="date" value={due} onChange={(e) => setDue(e.target.value)} />
        </Field>
        <Field label="Notes" htmlFor={`${id}-notes`}>
          <textarea id={`${id}-notes`} value={notes} onChange={(e) => setNotes(e.target.value)} />
        </Field>
        {task.link_title && (
          <p>
            Linked to{" "}
            {task.link_url ? <Link href={task.link_url}>{task.link_title}</Link> : <b>{task.link_title}</b>}
          </p>
        )}
        {error && (
          <p className="err" role="alert">
            {error}
          </p>
        )}
        <div className="actions">
          <Button variant="danger" onClick={remove} disabled={busy}>
            Delete
          </Button>
          <span className="row">
            <Button variant="quiet" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" busy={busy}>
              Save
            </Button>
          </span>
        </div>
      </form>
    </aside>
  );
}
