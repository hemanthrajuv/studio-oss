// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// workflows 3.3: /workflows, the templates a workspace can run. The built-in Film pipeline comes first and is
// cloned to be changed; "New with the copilot" opens a clone of it with the copilot panel open. API by st-wf1.

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import "@/components/board/board.css"; // .ledger
import { useCan } from "@/lib/session/useCan";
import { workflows, type Template } from "@/lib/workflows/api";

export function WorkflowsPage() {
  const canRun = useCan("workflows.run");
  const canManage = useCan("workflows.manage");
  const router = useRouter();
  const say = useToast();
  const [list, setList] = useState<Template[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    if (!canRun) return;
    workflows.templates().then(setList, (e) => {
      setList([]);
      say(e instanceof Error ? e.message : "Could not load the workflows.", { bad: true });
    });
  }, [canRun, say]);

  const clone = async (t: Template, copilot = false) => {
    setBusy(t.id);
    try {
      const c = await workflows.clone(t.id, t.latest_version);
      router.push(`/workflows/${encodeURIComponent(c.id)}${copilot ? "?copilot=1" : ""}`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not clone it.", { bad: true });
      setBusy(null);
    }
  };

  if (!canRun) {
    return (
      <WorkspaceShell>
        <div className="wide">
          <h1 className="big">Workflows</h1>
          <EmptyState>Workflows are for the people who run the production: owners, producers and directors.</EmptyState>
        </div>
      </WorkspaceShell>
    );
  }

  const builtin = list?.find((t) => t.builtin);
  return (
    <WorkspaceShell>
      <div className="wide" data-testid="workflows-page">
        <div className="page-head">
          <h1 className="big">Workflows</h1>
          {canManage && builtin && (
            <Button busy={busy === builtin.id} onClick={() => void clone(builtin, true)}>
              New with the copilot
            </Button>
          )}
        </div>
        <p className="hint">
          A workflow runs the stages one after another on a project: the same actions as the buttons, with your rights, a
          gate after each step and a budget for the paid ones. Start one from a project&rsquo;s board.
        </p>
        <Card title="Templates">
          {list === null ? (
            <p className="muted">Loading…</p>
          ) : (
            <table className="ledger" data-testid="templates">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Versions</th>
                  <th>Last edited</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {list.map((t) => (
                  <tr key={t.id} data-template={t.name}>
                    <td>
                      <Link href={`/workflows/${encodeURIComponent(t.id)}`}>{t.name}</Link> {t.builtin && <Badge>built in</Badge>}
                      {t.description && <div className="small muted">{t.description}</div>}
                      {t.source_template_id && (
                        <div className="small muted">
                          Cloned from {t.source_template_id === "builtin:film-pipeline" ? "Film pipeline" : "another template"} v{t.source_version}
                        </div>
                      )}
                    </td>
                    <td className="num">{t.version_count}</td>
                    <td>{t.updated_at ? new Date(t.updated_at).toLocaleString() : "—"}</td>
                    <td className="row">
                      {canManage && (
                        <Button size="small" busy={busy === t.id} onClick={() => void clone(t)} aria-label={`Clone ${t.name}`}>
                          Clone
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>
    </WorkspaceShell>
  );
}
