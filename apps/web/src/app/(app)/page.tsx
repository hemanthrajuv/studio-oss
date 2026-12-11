// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "@/components/board/board.css";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { NewProjectDialog } from "@/components/board/NewProjectDialog";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api } from "@/lib/api/client";
import type { Home } from "@/lib/api/board";
import { pid, shortDay } from "@/lib/projects";
import { useSession } from "@/lib/session/SessionProvider";
import { useCan } from "@/lib/session/useCan";

function greeting(now = new Date()) {
  const h = now.getHours();
  return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

export default function WorkspaceHome() {
  const { me } = useSession();
  const say = useToast();
  const canCreate = useCan("projects.create");
  const [home, setHome] = useState<Home | null>(null);
  const [creating, setCreating] = useState(false);
  const org = me.orgs.find((o) => o.id === me.active_org_id) ?? me.orgs[0];

  const load = useCallback(async () => {
    try {
      setHome(await api.get<Home>("/home"));
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load projects.", { bad: true });
      setHome({ projects: [], needs_you: [] });
    }
  }, [say]);

  useEffect(() => {
    setHome(null);
    void load();
  }, [load, me.active_org_id]);

  const firstName = me.user.name.split(" ")[0] || me.user.name;
  const newButton = canCreate && (
    <Button variant="primary" onClick={() => setCreating(true)}>
      New project
    </Button>
  );

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">
          {greeting()}, {firstName}.
        </h1>
        <p className="lede2">{org ? [org.company_name, org.name].filter((x, i, a) => x && a.indexOf(x) === i).join(" · ") : ""}</p>
        <div className="two">
          <section aria-label="Projects">
            {home === null ? (
              <p className="muted" aria-busy="true">
                Loading projects…
              </p>
            ) : home.projects.length === 0 ? (
              <EmptyState action={newButton}>No projects yet. Start one with a working title; everything else can come later.</EmptyState>
            ) : (
              <ul className="folders">
                {home.projects.map((p) => (
                  <li key={p.id} style={{ display: "flex" }}>
                    <Link className="folder" href={`/p/${pid(p.id)}`} style={{ flex: 1 }} data-testid="project-folder">
                      <span className="t">{p.title}</span>
                      {p.logline && <span className="l">{p.logline}</span>}
                      <span className="grow" />
                      {p.progress !== null && (
                        <span className="bar" aria-label={`${Math.round(p.progress * 100)}% through its gates`}>
                          <i style={{ width: `${Math.round(p.progress * 100)}%` }} />
                        </span>
                      )}
                      <span className="meta">
                        <span>{p.stage_name ?? ""}</span>
                        <span>{p.due_on ? `due ${shortDay(p.due_on)}` : ""}</span>
                      </span>
                      {p.next && <span className="next">{p.next.text}</span>}
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <aside className="margin">
            <section aria-label="Needs you">
              <h4>Needs you</h4>
              {home && home.needs_you.length === 0 ? (
                <p className="hint">Nothing is waiting on you.</p>
              ) : (
                <ul className="inbox" data-testid="needs-you">
                  {(home?.needs_you ?? []).map((n, i) => (
                    <li key={`${n.kind}:${n.link}:${i}`}>
                      <Link href={n.link ?? "/tasks"}>
                        <span className={`k ${n.kind}`} />
                        <span>
                          {n.text}
                          {n.due_on ? ` · due ${shortDay(n.due_on)}` : ""}
                        </span>
                        {n.project_title && <small>{n.project_title}</small>}
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
              <p className="hint" style={{ marginTop: 10 }}>
                <Link href="/tasks">All my tasks</Link>
              </p>
            </section>
            {canCreate && (
              <section>
                <h4>Start something</h4>
                <p className="hint">A working title is enough. You can rename it any time.</p>
                {newButton}
              </section>
            )}
          </aside>
        </div>
      </div>
      <NewProjectDialog open={creating} onClose={() => setCreating(false)} />
    </WorkspaceShell>
  );
}
