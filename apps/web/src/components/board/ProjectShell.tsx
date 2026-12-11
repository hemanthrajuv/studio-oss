// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./board.css";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import type { Stage } from "@/lib/api/board";
import type { Project } from "@/lib/api/types";
import { pid } from "@/lib/projects";
import { isTeam, useSession } from "@/lib/session/SessionProvider";

interface ProjectCtx {
  project: Project;
  stages: Stage[] | null;
  reloadStages: () => Promise<void>;
}

const Ctx = createContext<ProjectCtx | null>(null);

export function useProject(): ProjectCtx {
  const c = useContext(Ctx);
  if (!c) throw new Error("useProject outside ProjectShell");
  return c;
}

/** Stage kinds whose own pages exist, with their page; linked from the rail by the stage's name.
 *  development-stages: premise, script. preproduction-and-references: breakdown, cards, music (only when
 *  the project's template has a music stage). edit-and-delivery: edit, delivery. */
const STAGE_PAGES: Record<string, string> = { premise: "premise", script: "script", breakdown: "breakdown", preproduction: "cards", music: "music", edit: "edit", delivery: "delivery" };

/** Pre-production pages shown once the project has a breakdown stage (Cards too when no pre-production stage). */
function preproLinks(stages: Stage[]): [string, string][] {
  if (!stages.some((s) => s.kind === "breakdown")) return [];
  const cards: [string, string][] = stages.some((s) => s.kind === "preproduction") ? [] : [["/cards", "Cards"]];
  return [...cards, ["/shots", "Shots"], ["/storyboard", "Storyboard"], ["/sound", "Sound"], ["/library", "Library"]];
}

const SECTIONS: [string, string][] = [
  ["/board", "Board"],
  ["/review", "Review"], // review-and-approval: review queue
  ["/activity", "Activity"],
  ["/budget", "Budget"],
  ["/assets", "Assets"],
  ["/jobs", "Jobs"], // generation-core: job monitor
  ["/settings/stages", "Stages"],
  ["/settings/models", "Models"], // generation-core: project model overrides, intended use, credits
  ["/settings/review", "Review settings"], // review-and-approval: checks, keyframe gate (team)
];

/** Team-only sections: client review deliverables (review-and-approval) and project members. */
const TEAM_SECTIONS: [string, string][] = [
  ["/deliverables", "Deliverables"],
  ["/members", "Members"],
];

/** Signed-in project frame: loads the project and its stages, shows the project's section rail. */
export function ProjectShell({ projectId, children }: { projectId: string; children: ReactNode }) {
  // people-and-roles: project members and client shares are a team feature (hidden for solo makers).
  const team = isTeam(useSession().me);
  const say = useToast();
  const pathname = usePathname();
  const [project, setProject] = useState<Project | null | "missing">(null);
  const [stages, setStages] = useState<Stage[] | null>(null);
  const base = `/p/${pid(projectId)}`;

  const reloadStages = useCallback(async () => {
    try {
      setStages(await api.get<Stage[]>(`/projects/${pid(projectId)}/stages`));
    } catch (e) {
      setStages([]);
      if (!(e instanceof ApiError && e.status === 403)) say(e instanceof Error ? e.message : "Could not load stages.", { bad: true });
    }
  }, [projectId, say]);

  useEffect(() => {
    (async () => {
      try {
        setProject(await api.get<Project>(`/projects/${pid(projectId)}`));
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) setProject("missing");
        else say(e instanceof Error ? e.message : "Could not load the project.", { bad: true });
        return;
      }
      await reloadStages();
    })();
  }, [projectId, reloadStages, say]);

  if (project === "missing")
    return (
      <WorkspaceShell>
        <div className="narrow blank">
          <p>This project does not exist, or you cannot see it.</p>
          <Link className="btn" href="/">
            Back to the desk
          </Link>
        </div>
      </WorkspaceShell>
    );

  const here = pathname?.replace(/\/$/, "") ?? "";
  const subrail = (
    <>
      <h1 className="film-title" style={{ margin: 0 }}>
        {project?.title ?? " "}
      </h1>
      <nav className="rail" aria-label="Project">
        <Link href={base} aria-current={here === base ? "page" : undefined}>
          Desk
        </Link>
        {(stages ?? [])
          .filter((s) => s.kind in STAGE_PAGES)
          .map((s) => {
            const href = `${base}/${STAGE_PAGES[s.kind]}`;
            const on = here === href || here.startsWith(`${href}/`);
            return (
              <Link key={s.id} href={href} aria-current={on ? "page" : undefined}>
                {s.name}
                {s.state === "passed" && <span className="tick">✓</span>}
                {s.state === "needs_look" && <span className="flagdot" title="Needs a look" />}
              </Link>
            );
          })}
        {preproLinks(stages ?? []).map(([suffix, label]) => {
          const on = here === base + suffix || here.startsWith(`${base + suffix}/`);
          return (
            <Link key={label} href={base + suffix} aria-current={on ? "page" : undefined}>
              {label}
            </Link>
          );
        })}
        {(team ? [...SECTIONS, ...TEAM_SECTIONS] : SECTIONS).map(([suffix, label]) => (
          <Link key={label} href={base + suffix} aria-current={here === base + suffix ? "page" : undefined}>
            {label}
          </Link>
        ))}
      </nav>
    </>
  );

  return (
    <WorkspaceShell subrail={subrail}>
      {project ? (
        <Ctx.Provider value={{ project, stages, reloadStages }}>{children}</Ctx.Provider>
      ) : (
        <div className="wide" aria-busy="true" />
      )}
    </WorkspaceShell>
  );
}
