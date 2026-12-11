// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import Link from "next/link";
import { useEffect, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { InviteDialog } from "@/components/people/InviteDialog";
import { InstalledPlugins } from "@/components/settings/InstalledPlugins";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api } from "@/lib/api/client";
import { isTeam, useSession, workspaceOf } from "@/lib/session/SessionProvider";
import { useCan } from "@/lib/session/useCan";

/** Workspace settings. In solo mode "Invite people" is the only hint that a team exists. */
export default function SettingsPage() {
  const { me, reload } = useSession();
  const say = useToast();
  const id = useId();
  const org = me.orgs.find((o) => o.id === me.active_org_id) ?? me.orgs[0];
  const canRename = useCan("workspace.manage");
  const canInvite = useCan("members.manage");
  const canSpend = useCan("spend.view_all");
  const canOwnSpend = useCan("spend.view_own");
  const canProviders = useCan("providers.manage");
  const canAgents = useCan("agents.audit.view");
  const canConnect = useCan("tokens.manage"); // copilot-and-mcp: tokens for Claude Code and Claude Desktop
  const canLearn = useCan("learning.view"); // learning-loop: model picks are for the team, never clients
  const ws = workspaceOf(me);
  const current = ws?.name ?? org?.company_name ?? "";
  const [name, setName] = useState(current);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [inviting, setInviting] = useState(false);
  const team = isTeam(me);

  useEffect(() => setName(current), [current]);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) {
      setError("Give the workspace a name.");
      return;
    }
    setError(null);
    setBusy(true);
    try {
      await api.patch("/workspace", { name: name.trim() });
      await reload();
      say("Workspace renamed.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not rename the workspace.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">Settings</h1>
        <p className="lede2">{current}</p>
        <div className="two">
          <Card title="Workspace">
            <form onSubmit={save} noValidate>
              <Field label="Workspace name" htmlFor={`${id}-name`} error={error}>
                <Input
                  id={`${id}-name`}
                  value={name}
                  maxLength={200}
                  disabled={!canRename}
                  onChange={(e) => setName(e.target.value)}
                />
              </Field>
              {canRename && (
                <Button type="submit" busy={busy} disabled={name.trim() === current}>
                  Save
                </Button>
              )}
            </form>
          </Card>
          <aside className="margin">
            {canInvite && (
              <section>
                <h4>People</h4>
                <p className="hint">
                  {team
                    ? "Invite someone by email or with a link, with the role they should have."
                    : "Working alone? Bring in a producer, a director, artists or a client. Your work stays as it is."}
                </p>
                <div className="row">
                  <Button variant={team ? "default" : "primary"} onClick={() => setInviting(true)}>
                    Invite people
                  </Button>
                  {team && (
                    <Link className="btn quiet" href="/team">
                      Team
                    </Link>
                  )}
                </div>
              </section>
            )}
            {/* generation-core: the model for each step, and where models come from */}
            <section aria-labelledby={`${id}-generation`}>
              <h4 id={`${id}-generation`}>Generation</h4>
              <p className="hint">The model each step uses, licence facts, and the providers that make pictures and video.</p>
              <div className="row">
                <Link className="btn" href="/settings/models">
                  Models
                </Link>
                {/* learning-loop: which model wins for each scenario, from evals and the arena */}
                {canLearn && (
                  <Link className="btn quiet" href="/models">
                    Model picks
                  </Link>
                )}
                {canProviders && (
                  <Link className="btn quiet" href="/settings/providers">
                    Providers
                  </Link>
                )}
              </div>
            </section>
            {/* agent-security: switches, limits, research domains and the audit log */}
            {canAgents && (
              <section>
                <h4>Agents &amp; security</h4>
                <p className="hint">Pause the assistants, set their limits and read everything they did.</p>
                <Link className="btn" href="/settings/agents">
                  Agents &amp; security
                </Link>
              </section>
            )}
            {canConnect && (
              <section>
                <h4>Connect Claude</h4>
                <p className="hint">Tokens that let Claude Code or Claude Desktop work in Studio as you.</p>
                <Link className="btn" href="/settings/connect">
                  Connect Claude
                </Link>
              </section>
            )}
            {(canSpend || canOwnSpend) && (
              <section>
                <h4>Spend</h4>
                <p className="hint">What model calls and generation have cost, by project and model.</p>
                <Link className="btn" href="/spend">
                  {canSpend ? "Open spend" : "My usage"}
                </Link>
              </section>
            )}
          </aside>
        </div>
        {/* open-source-release 7.5: owners only (the section renders nothing for anyone else) */}
        <InstalledPlugins />
      </div>
      <InviteDialog open={inviting} onClose={() => setInviting(false)} onCreated={() => void reload()} />
    </WorkspaceShell>
  );
}
