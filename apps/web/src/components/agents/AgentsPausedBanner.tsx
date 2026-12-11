// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./agents.css";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import type { AgentsStatus } from "@/lib/api/agents";
import { useSession } from "@/lib/session/SessionProvider";
import { useCan } from "@/lib/session/useCan";

const LABEL: Record<string, string> = {
  copilot: "Copilot",
  mcp: "MCP clients",
  research: "Research",
  writing: "Writing jobs",
  judges: "Judges",
  workflows: "Workflows",
};

// One poll per page for every banner; the settings page calls refreshPauseState() after a switch.
const listeners = new Set<() => void>();
export function refreshPauseState() {
  listeners.forEach((l) => l());
}

/**
 * The yellow strip under the slate on every signed-in page while any agent group is paused. Reads
 * GET /agents/status, which any workspace member may read (clients get 403 and never see it).
 */
export function AgentsPausedBanner() {
  const { me } = useSession();
  const canManage = useCan("agents.manage");
  const [s, setS] = useState<AgentsStatus | null>(null);
  const key = `${me.user.id}:${me.active_org_id ?? ""}`;

  useEffect(() => {
    let live = true;
    const poll = () =>
      api.get<AgentsStatus>("/agents/status").then(
        (r) => live && setS(r),
        () => live && setS(null),
      );
    void poll();
    listeners.add(poll);
    const t = window.setInterval(poll, 30_000);
    return () => {
      live = false;
      listeners.delete(poll);
      window.clearInterval(t);
    };
  }, [key]);

  if (!s || !s.paused) return null;
  const what = s.groups.includes("*") ? "All agents are paused" : `Paused: ${s.groups.map((g) => LABEL[g] ?? g).join(", ")}`;
  return (
    <div className="ag-banner" role="status" data-testid="agents-paused-banner">
      {what}
      {s.by === "instance" ? " for the whole instance by the operator" : ""}. Features that use them refuse new calls; everything
      else keeps working.
      {canManage && <Link href="/settings/agents">Agents &amp; security</Link>}
    </div>
  );
}
