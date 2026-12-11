// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./review.css";
import "@/components/generation/generation.css";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useProject } from "@/components/board/ProjectShell";
import { api, ApiError } from "@/lib/api/client";
import type { Keyframe } from "@/lib/api/generation";
import { subjectPath, type Comment, type Comments, type GateState, type Review } from "@/lib/api/review";
import { useCan } from "@/lib/session/useCan";
import { CheckCard } from "./CheckCard";
import { CommentLayer, type CommentSource, type Thread } from "./CommentLayer";
import { CompareDialog, type Ref } from "./CompareDialog";
import { AnimateGate } from "./GateNotice";
import { VerdictPanel } from "./VerdictPanel";

function thread(c: Comment, names: Map<string, string>): Thread {
  const t = c.task as { title?: string; status?: string; assignee_id?: string | null; due_on?: string | null } | null;
  return {
    id: c.id,
    frame: c.frame,
    x: c.x,
    y: c.y,
    body: c.body,
    drawing: c.drawing as Record<string, unknown>[] | null,
    parent_id: c.parent_id,
    author: String(c.author?.name ?? "Someone"),
    client: c.client,
    created_at: c.created_at,
    resolved_at: c.resolved_at,
    task: t
      ? { title: t.title, state: t.status, due_on: t.due_on, assignee: t.assignee_id ? { name: names.get(t.assignee_id) ?? "someone" } : null }
      : null,
    replies: (c.replies ?? []).map((r) => thread(r, names)),
  };
}

/** The team's comment source for one subject: the review comment endpoints, tasks through comment → task. */
export function useTeamComments(projectId: string, kind: string, id: string): CommentSource {
  const canComment = useCan("comments.create", projectId);
  const canTask = useCan("tasks.edit", projectId);
  const [people, setPeople] = useState<{ id: string; name: string }[]>([]);
  useEffect(() => {
    api.get<{ user_id: string; name: string; role: string }[]>(`/projects/${encodeURIComponent(projectId)}/members`).then(
      (ms) => setPeople(ms.filter((m) => m.role !== "client").map((m) => ({ id: m.user_id, name: m.name }))),
      () => setPeople([]),
    );
  }, [projectId]);
  const names = useMemo(() => new Map(people.map((p) => [p.id, p.name])), [people]);
  const base = `/review/${encodeURIComponent(kind)}/${encodeURIComponent(id)}/comments`;
  return useMemo<CommentSource>(
    () => ({
      key: `${kind}:${id}:${people.length}`,
      canComment,
      assignees: people,
      load: async () => {
        const r = await api.get<Comments>(base);
        const p = r.previous as { kind?: string; id?: string; label?: string; comments?: number } | null;
        return {
          open: r.open.map((c) => thread(c, names)),
          resolved: r.resolved.map((c) => thread(c, names)),
          previous: p?.id ? { label: p.label, count: p.comments, href: subjectPath(projectId, String(p.kind), p.id) } : null,
        };
      },
      create: async (c) => {
        await api.post(base, c);
      },
      resolve: canComment ? async (cid, resolved) => void (await api.patch(`/comments/${encodeURIComponent(cid)}`, { resolved })) : undefined,
      toTask: canTask
        ? async (cid, t) =>
            void (await api.post(`/comments/${encodeURIComponent(cid)}/task`, { title: t.title, assignee_id: t.assignee_id, due_on: t.due_on }))
        : undefined,
    }),
    [kind, id, base, canComment, canTask, people, names, projectId],
  );
}

/**
 * Review one output version: the player with its comment layer, the verdict panel with history and
 * "needs a look", the keyframe gate, the automatic check, and compare with another version of the shot.
 */
/** Another version of the same shot to compare with. */
interface Sibling {
  id: string;
  label: string;
  ready: boolean;
}

export function ReviewSubjectPage({ kind, subjectId }: { kind: string; subjectId: string }) {
  const { project } = useProject();
  const [review, setReview] = useState<Review | null | "missing">(null);
  const [siblings, setSiblings] = useState<Sibling[]>([]);
  const [compare, setCompare] = useState<[Ref, Ref] | null>(null);
  const source = useTeamComments(project.id, kind, subjectId);

  const load = useCallback(async () => {
    try {
      setReview(await api.get<Review>(`/review/${encodeURIComponent(kind)}/${encodeURIComponent(subjectId)}`));
    } catch (e) {
      setReview(e instanceof ApiError && (e.status === 404 || e.status === 400) ? "missing" : null);
    }
  }, [kind, subjectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const shotId = review && review !== "missing" ? review.subject.shot_id : null;
  useEffect(() => {
    if (!shotId) return;
    const shot = encodeURIComponent(shotId);
    if (kind === "keyframe")
      api.get<Keyframe[]>(`/shots/${shot}/keyframes`).then(
        (ks) => setSiblings(ks.map((k) => ({ id: k.id, ready: k.state === "ready", label: `${k.tier === "final" ? "Final" : "Draft"} ${k.n}` }))),
        () => setSiblings([]),
      );
    else if (kind === "take")
      // takes-and-edits' GET /shots/{id}/takes (typed here until the shared client is regenerated)
      api.get<{ takes: { id: string; label: string; state: string }[] }>(`/shots/${shot}/takes`).then(
        (r) => setSiblings(r.takes.map((t) => ({ id: t.id, ready: t.state === "ready", label: t.label }))),
        () => setSiblings([]),
      );
  }, [shotId, kind]);

  if (review === "missing")
    return (
      <div className="wide blank">
        <p>This output does not exist, or you cannot see it.</p>
        <Link className="btn" href={`/p/${project.id}/review`}>
          Back to the review queue
        </Link>
      </div>
    );
  if (!review) return <div className="wide" aria-busy="true" />;
  const s = review.subject;
  const others = siblings.filter((k) => k.id !== s.id && k.ready);

  return (
    <div className="wide" data-testid="review-page">
      <p className="small muted" style={{ margin: "0 0 4px" }}>
        <Link href={`/p/${project.id}/review`}>Review</Link>
        {s.shot_id && (
          <>
            {" "}
            / <Link href={`/p/${project.id}/shots/${s.shot_id}`}>Shot</Link>
          </>
        )}{" "}
        / {s.label}
      </p>
      <h2 className="sec">{s.label}</h2>
      <div className="rv-grid">
        <CommentLayer source={source} src={s.media?.url} isVideo={s.is_video} fps={s.fps} alt={s.label} caption={s.label.toUpperCase()} />
        <aside className="margin" style={{ position: "static" }}>
          <section aria-label="Verdict">
            <h4>Verdict</h4>
            <VerdictPanel kind={s.kind} id={s.id} projectId={project.id} onChanged={() => void load()} />
          </section>
          {review.gate && (
            <section aria-label="Keyframe gate">
              <h4>Animation</h4>
              <AnimateGate gate={review.gate as unknown as GateState} label={s.label} />
            </section>
          )}
          <section aria-label="Automatic check">
            <h4>Automatic check</h4>
            <CheckCard kind={s.kind} id={s.id} projectId={project.id} isVideo={s.is_video} />
          </section>
          {others.length > 0 && (
            <section aria-label="Compare">
              <h4>Compare</h4>
              <label className="row small">
                With
                <select
                  aria-label="Compare with"
                  value=""
                  onChange={(e) => e.target.value && setCompare([{ kind: s.kind, id: s.id }, { kind: s.kind, id: e.target.value }])}
                >
                  <option value="">another version…</option>
                  {others.map((k) => (
                    <option key={k.id} value={k.id}>
                      {k.label}
                    </option>
                  ))}
                </select>
              </label>
            </section>
          )}
        </aside>
      </div>
      <CompareDialog a={compare?.[0] ?? null} b={compare?.[1] ?? null} onClose={() => setCompare(null)} />
    </div>
  );
}
