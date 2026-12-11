// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./board.css";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { EmptyState } from "@/components/EmptyState";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api } from "@/lib/api/client";
import type { MyGate, MyTask, MyTasks } from "@/lib/api/board";
import { gateLabel, isOverdue, pid, shortDay, STATUS_LABEL } from "@/lib/projects";

type Row = { kind: "task"; due: string | null; created: string; task: MyTask } | { kind: "gate"; due: string | null; created: string; gate: MyGate };

/** Everything waiting on me across the workspace's projects, earliest due first, undated last. */
export function MyTasksPage() {
  const say = useToast();
  const [data, setData] = useState<MyTasks | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api.get<MyTasks>("/me/tasks"));
    } catch (e) {
      setData({ tasks: [], gates: [] });
      say(e instanceof Error ? e.message : "Could not load your tasks.", { bad: true });
    }
  }, [say]);

  useEffect(() => {
    void load();
  }, [load]);

  const done = async (t: MyTask) => {
    try {
      await api.patch(`/tasks/${pid(t.id)}`, { status: "done" });
      say(`Done: ${t.title}.`);
      await load();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not mark it done.", { bad: true });
    }
  };

  // The API returns tasks already sorted; gates are merged in by due date, undated last.
  const rows: Row[] = data
    ? [
        ...data.tasks.map((task) => ({ kind: "task" as const, due: task.due_on, created: task.created_at, task })),
        ...data.gates.map((gate) => ({ kind: "gate" as const, due: gate.due_on, created: "", gate })),
      ].sort((a, b) => (a.due === b.due ? 0 : a.due === null ? 1 : b.due === null ? -1 : a.due < b.due ? -1 : 1))
    : [];

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">My tasks</h1>
        <p className="lede2">Everything waiting on you, in every project, earliest due first.</p>
        {data === null ? (
          <p className="muted" aria-busy="true">
            Loading…
          </p>
        ) : rows.length === 0 ? (
          <EmptyState>Nothing is waiting on you.</EmptyState>
        ) : (
          <ul className="mytasks" data-testid="my-tasks">
            {rows.map((r) =>
              r.kind === "task" ? (
                <li key={r.task.id} data-testid="my-task">
                  <input type="checkbox" aria-label={`Mark ${r.task.title} done`} onChange={() => done(r.task)} />
                  <Link href={`/p/${pid(r.task.project_id)}/board`}>{r.task.title}</Link>
                  <span className={isOverdue(r.due) ? "due late" : "due"}>{r.due ? `due ${shortDay(r.due)}` : "no date"}</span>
                  <small>
                    {r.task.project_title} · {STATUS_LABEL[r.task.status]}
                    {r.task.blocked_by ? ` · waits for ${r.task.blocked_by}` : ""}
                  </small>
                </li>
              ) : (
                <li key={`${r.gate.stage_id}`} data-testid="my-gate">
                  <span className="pill flag" aria-hidden="true" style={{ padding: "0 5px" }}>
                    ◆
                  </span>
                  <Link href={`/p/${pid(r.gate.project_id)}`}>
                    Approve {gateLabel(r.gate.gate) || "the gate"}: {r.gate.stage_name}
                  </Link>
                  <span className={isOverdue(r.due) ? "due late" : "due"}>{r.due ? `due ${shortDay(r.due)}` : ""}</span>
                  <small>{r.gate.project_title}</small>
                </li>
              ),
            )}
          </ul>
        )}
      </div>
    </WorkspaceShell>
  );
}
