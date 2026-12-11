// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Frame for the writing pages (/p/[id]/brainstorm, premise, script, facts), inside projects-and-board's
// ProjectShell (which owns the slate and the project sub-rail): a small writing tab strip, the project's
// writing state in context, and the read-aloud bar.

import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useToast } from "@/components/Toast";
import { ApiError } from "@/lib/api/client";
import type { Project } from "@/lib/api/types";
import { useProject } from "@/components/board/ProjectShell";
import { isTeam, useSession } from "@/lib/session/SessionProvider";
import { writingApi, type WritingApi, type WritingState } from "@/lib/writing/api";
import { ReadAloudProvider } from "./ReadAloud";
import "./writing.css";

interface WritingCtx {
  projectId: string;
  project: Project;
  state: WritingState;
  w: WritingApi;
  reload: () => Promise<void>;
  solo: boolean;
}

const Ctx = createContext<WritingCtx | null>(null);

export function useWriting(): WritingCtx {
  const c = useContext(Ctx);
  if (!c) throw new Error("useWriting outside WritingShell");
  return c;
}

const TABS = [
  ["brainstorm", "Brainstorm"],
  ["premise", "Premise"],
  ["script", "Script"],
  ["facts", "Facts"],
] as const;

export function WritingShell({ projectId, children }: { projectId: string; children: ReactNode }) {
  const say = useToast();
  const { me } = useSession();
  const pathname = usePathname();
  const w = useMemo(() => writingApi(projectId), [projectId]);
  const { project, reloadStages } = useProject();
  const [state, setState] = useState<WritingState | null>(null);
  const [missing, setMissing] = useState(false);
  const pid = encodeURIComponent(projectId);

  const loadState = useCallback(async () => {
    try {
      setState(await w.state());
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setMissing(true);
      else say(e instanceof Error ? e.message : "Could not load the writing.", { bad: true });
    }
  }, [w, say]);

  // After an approval, a gate pass or a new version, the project menu's stage marks change too.
  const reload = useCallback(async () => {
    await Promise.all([loadState(), reloadStages().catch(() => {})]);
  }, [loadState, reloadStages]);

  useEffect(() => {
    void loadState();
  }, [loadState]);

  const item = (k: string) => state?.items.find((i) => i.kind === k);
  const mark = (k: string) => {
    if (k === "premise" || k === "script") {
      const it = item(k);
      if (it?.status === "approved") return <span className="tick" aria-label="approved">✓</span>;
      if (it?.status === "needs_a_look") return <span className="flagdot" title="Needs a look" />;
    }
    if (k === "brainstorm" && state?.chosen_logline) return <span className="tick" aria-label="logline chosen">✓</span>;
    return null;
  };

  if (missing)
    return (
      <div className="narrow blank">
        <p>This project does not exist, or you cannot see it.</p>
        <Link className="btn" href="/">
          Back to the desk
        </Link>
      </div>
    );

  return (
    <ReadAloudProvider>
      <div className="wr">
        <nav className="wr-tabs" aria-label="Writing">
          {TABS.map(([k, label]) => {
            const href = `/p/${pid}/${k}`;
            return (
              <Link key={k} href={href} aria-current={pathname?.startsWith(href) ? "page" : undefined}>
                {label}
                {mark(k)}
              </Link>
            );
          })}
        </nav>
        {project && state ? (
          <Ctx.Provider value={{ projectId, project, state, w, reload, solo: !isTeam(me) }}>{children}</Ctx.Provider>
        ) : (
          <p className="muted" style={{ textAlign: "center" }}>
            Loading…
          </p>
        )}
      </div>
    </ReadAloudProvider>
  );
}
