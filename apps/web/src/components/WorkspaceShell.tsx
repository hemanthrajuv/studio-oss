// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";
import { AgentsPausedBanner } from "@/components/agents/AgentsPausedBanner";
import { AppShell } from "@/components/AppShell";
import { NotificationBell } from "@/components/board/NotificationBell";
import { Button } from "@/components/Button";
import { CopilotButton, pageOf } from "@/components/copilot/Copilot";
import { useToast } from "@/components/Toast";
import { isTeam, useSession } from "@/lib/session/SessionProvider";
import { useCan } from "@/lib/session/useCan";

/**
 * The signed-in shell: Desk link, Team and Spend once the workspace is a team (a solo maker never
 * sees them), Settings, the org switcher (only with more than one org) and the account menu.
 */
export function WorkspaceShell({ children, subrail }: { children: ReactNode; subrail?: ReactNode }) {
  const { me, signOut, activateOrg } = useSession();
  const pathname = usePathname();
  const say = useToast();
  const [busy, setBusy] = useState(false);
  const canLearn = useCan("learning.view"); // learning-loop: the prompt library is for the team, never clients
  const canTrace = useCan("traces.view");
  const canWorkflows = useCan("workflows.run"); // workflows: owners, producers, directors
  const canArena = useCan("arena.vote"); // evals-and-arena: blind comparisons; clients and guests have none
  const canCopilot = useCan("copilot.use", pageOf(pathname).projectId ?? undefined); // copilot-and-mcp: never clients

  const switchOrg = async (orgId: string) => {
    setBusy(true);
    try {
      await activateOrg(orgId);
      say("Switched organisation.");
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not switch.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const out = async (everywhere: boolean) => {
    try {
      await signOut(everywhere);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not sign out.", { bad: true });
    }
  };

  const tools = (
    <>
      {me.orgs.length > 1 && (
        <label className="row small">
          <span className="sr-only">Organisation</span>
          <select
            aria-label="Organisation"
            value={me.active_org_id ?? ""}
            disabled={busy}
            onChange={(e) => switchOrg(e.target.value)}
          >
            {me.orgs.map((o) => (
              <option key={o.id} value={o.id}>
                {o.company_name && o.company_name !== o.name ? `${o.company_name} · ${o.name}` : o.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {canCopilot && <CopilotButton />}
      <NotificationBell />
      <Link className="who" href="/settings" aria-current={pathname === "/settings" ? "page" : undefined}>
        Settings
      </Link>
      <span className="who">{me.user.name}</span>
      <Button size="small" variant="quiet" onClick={() => out(false)}>
        Sign out
      </Button>
      <Button size="small" variant="quiet" onClick={() => out(true)} title="End every session of this account">
        Sign out everywhere
      </Button>
    </>
  );

  const nav = [
    { href: "/", label: "Desk", current: pathname === "/" },
    { href: "/tasks", label: "My tasks", current: pathname === "/tasks" },
    { href: "/library", label: "Library", current: pathname.startsWith("/library") }, // preproduction-and-references
  ];
  if (canLearn) {
    nav.push({ href: "/prompts", label: "Prompt library", current: pathname.startsWith("/prompts") });
    nav.push({ href: "/models", label: "Models", current: pathname.startsWith("/models") });
    nav.push({ href: "/evals", label: "Evals & rubrics", current: pathname.startsWith("/evals") });
    nav.push({ href: "/feedback", label: "Feedback", current: pathname.startsWith("/feedback") });
  }
  if (canWorkflows) nav.push({ href: "/workflows", label: "Workflows", current: pathname.startsWith("/workflows") });
  if (canArena) nav.push({ href: "/arena", label: "Arena", current: pathname.startsWith("/arena") });
  if (canTrace) nav.push({ href: "/traces", label: "Traces", current: pathname.startsWith("/traces") });
  if (isTeam(me)) {
    nav.push({ href: "/team", label: "Team", current: pathname === "/team" });
    nav.push({ href: "/spend", label: "Spend", current: pathname === "/spend" });
  }

  return (
    <AppShell nav={nav} tools={tools} subrail={subrail} banner={<AgentsPausedBanner />}>
      {children}
    </AppShell>
  );
}
