// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { EmptyState } from "@/components/EmptyState";
import { useToast } from "@/components/Toast";
import { api } from "@/lib/api/client";
import type { ActivityEntry, Desk } from "@/lib/api/board";
import { gateLabel, pid, when } from "@/lib/projects";
import { GatePanel } from "./GatePanel";
import { useProject } from "./ProjectShell";

export function ActivityFeed({ items }: { items: ActivityEntry[] }) {
  if (!items.length) return <p className="hint">Nothing has happened here yet.</p>;
  return (
    <ul className="feed" data-testid="activity-feed">
      {items.map((a) => (
        <li key={a.id}>
          <span>
            <b>{a.actor_name ?? "Studio"}</b> {a.summary}
            {a.item_title &&
              (a.item_removed ? (
                <>
                  {" "}
                  <span className="removed">{a.item_title}</span> <small>(removed)</small>
                </>
              ) : a.item_url ? (
                <>
                  {" "}
                  <Link href={a.item_url}>{a.item_title}</Link>
                </>
              ) : null)}
            {a.via !== "app" && <span className="via">via {a.via === "token" ? "API" : a.via}</span>}
          </span>
          <small>{when(a.at)}</small>
        </li>
      ))}
    </ul>
  );
}

/** Where the film stands: stage rail, next step, blocked work, recent activity, budget warning. */
export function DeskPage() {
  const { project, stages, reloadStages } = useProject();
  const say = useToast();
  const [desk, setDesk] = useState<Desk | null>(null);
  const [picked, setPicked] = useState<string | null>(null); // a stage chosen on the rail; default the current one

  const load = useCallback(async () => {
    try {
      setDesk(await api.get<Desk>(`/projects/${pid(project.id)}/desk`));
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load the desk.", { bad: true });
    }
  }, [project.id, say]);

  useEffect(() => {
    void load();
  }, [load]);

  const refresh = async () => {
    await Promise.all([load(), reloadStages()]);
  };

  if (!desk) return <div className="wide" aria-busy="true" />;

  const current = stages?.find((s) => s.id === (picked ?? desk.stage?.id));
  const w = desk.budget_warning;

  return (
    <div className="wide" data-testid="desk">
      {w && (
        <div className={w.threshold >= 100 ? "banner bad" : "banner"} role="status" data-testid="budget-warning">
          {w.scope === "stage" && w.stage_name ? `${w.stage_name}: ` : "Budget: "}
          {Math.round(w.percent ?? 0)}% of the {w.metric === "gpu_hours" ? "GPU hours" : "credits"} used
          {w.threshold >= 100 ? ", over the plan." : "."} <Link href={`/p/${pid(project.id)}/budget`}>See the budget</Link>
        </div>
      )}

      <ol className="stagerail" aria-label="Stages">
        {desk.stages.map((s) => (
          <li key={s.id} data-state={s.state} aria-current={s.current ? "step" : undefined}>
            <button type="button" aria-pressed={current?.id === s.id} onClick={() => setPicked(s.id)} title={s.gate ? `Show ${gateLabel(s.gate)}` : undefined}>
              <span className="n">{s.name}</span>
              <span className="g">
                {s.gate ? gateLabel(s.gate) : " "}
                {s.state === "passed" ? " ✓" : s.state === "needs_look" ? " · needs a look" : ""}
              </span>
            </button>
          </li>
        ))}
      </ol>

      <div className="two">
        <div>
          <section className="nextcard" aria-label="Next step" data-testid="next-step">
            <h3>Next step{desk.stage ? ` · ${desk.stage.name}` : ""}</h3>
            {desk.next ? (
              <>
                <p>{desk.next.text}</p>
                {desk.next.link && (
                  <Link className="btn primary" href={desk.next.link}>
                    Open
                  </Link>
                )}
              </>
            ) : (
              <p>Every gate has passed. The film is delivered.</p>
            )}
          </section>

          <section aria-label="Recent activity">
            <h2 className="sec" style={{ fontSize: 22 }}>
              Recent activity
            </h2>
            <ActivityFeed items={desk.activity} />
            <p>
              <Link href={`/p/${pid(project.id)}/activity`}>All activity</Link>
            </p>
          </section>
        </div>

        <aside className="margin">
          {current && current.gate && <GatePanel projectId={project.id} stage={current} onChange={refresh} />}
          <section>
            <h4>Blocked</h4>
            {desk.blocked.length === 0 ? (
              <p className="hint">Nothing is waiting on a gate.</p>
            ) : (
              <ul className="blocked" data-testid="blocked">
                {desk.blocked.map((b, i) => (
                  <li key={b.task_id ?? i}>
                    {b.link ? <Link href={b.link}>{b.text}</Link> : b.text}
                    <small>waits for {b.gate}</small>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section>
            <h4>Progress</h4>
            <div className="bar" aria-label={`${Math.round(desk.progress * 100)}% of gates passed`}>
              <i style={{ width: `${Math.round(desk.progress * 100)}%` }} />
            </div>
          </section>
          {stages && stages.length === 0 && <EmptyState>This project has no stages.</EmptyState>}
        </aside>
      </div>
    </div>
  );
}
