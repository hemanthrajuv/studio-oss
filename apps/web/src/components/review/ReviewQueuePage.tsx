// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./review.css";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useProject } from "@/components/board/ProjectShell";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { api, ApiError } from "@/lib/api/client";
import { pct, subjectPath, when, type Flag, type Queue, type QueueItem } from "@/lib/api/review";
import { CompareDialog, type Ref } from "./CompareDialog";
import { NeedsLookBanner, VerdictPanel } from "./VerdictPanel";

function Thumb({ item }: { item: QueueItem }) {
  const s = item.subject;
  const url = s.media?.url;
  return (
    <div className="rv-thumb">
      {!url ? (
        <span className="small" style={{ color: "#bbb" }}>
          {s.state}
        </span>
      ) : s.is_video ? (
        <video src={url} muted playsInline preload="metadata" aria-label={s.label} />
      ) : (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={url} alt={s.label} />
      )}
    </div>
  );
}

/**
 * The project's review queue: every keyframe and take with no verdict yet or that needs a look, by shot,
 * likely failures from automatic checks first. Each can be approved or rejected without leaving the page;
 * pick two to compare them.
 */
export function ReviewQueuePage() {
  const { project } = useProject();
  const [queue, setQueue] = useState<Queue | null | "denied">(null);
  const [flags, setFlags] = useState<Flag[]>([]);
  const [picked, setPicked] = useState<Ref[]>([]);
  const [compare, setCompare] = useState<[Ref, Ref] | null>(null);
  const pid = encodeURIComponent(project.id);

  const load = useCallback(async () => {
    try {
      const [q, f] = await Promise.all([api.get<Queue>(`/projects/${pid}/review-queue`), api.get<Flag[]>(`/projects/${pid}/flags?status=open`)]);
      setQueue(q);
      setFlags(f);
    } catch (e) {
      setQueue(e instanceof ApiError && e.status === 403 ? "denied" : null);
    }
  }, [pid]);

  useEffect(() => {
    void load();
  }, [load]);

  if (queue === "denied")
    return (
      <div className="wide blank">
        <p>The review queue is for the production team.</p>
      </div>
    );
  if (!queue) return <div className="wide" aria-busy="true" />;

  // group by shot in the order the API gives (likely failures first, then film order)
  const groups: { code: string; items: QueueItem[] }[] = [];
  for (const it of queue.items) {
    const code = it.shot_code ?? "No shot";
    const g = groups.find((x) => x.code === code);
    if (g) g.items.push(it);
    else groups.push({ code, items: [it] });
  }
  const isPicked = (it: QueueItem) => picked.some((p) => p.id === it.subject.id);
  const pick = (it: QueueItem) =>
    setPicked((cur) =>
      isPicked(it) ? cur.filter((p) => p.id !== it.subject.id) : [...cur, { kind: it.subject.kind, id: it.subject.id }].slice(-2),
    );

  return (
    <div className="wide" data-testid="review-queue">
      <h2 className="sec">Review</h2>
      <p className="lede2">
        Everything made in this project that nobody has judged yet, or that needs a look again. Automatic checks put likely failures first; they
        never decide.
      </p>
      <div className="row" style={{ marginBottom: 14 }}>
        <span className="small muted">
          {queue.items.length} to review{picked.length ? ` · ${picked.length} picked to compare` : ""}
        </span>
        <Button size="small" disabled={picked.length !== 2} onClick={() => setCompare([picked[0], picked[1]])}>
          Compare the two picked
        </Button>
      </div>

      {queue.items.length === 0 ? (
        <p className="hint">Nothing waits for review.</p>
      ) : (
        <div className="rv-queue">
          {groups.map((g) => (
            <section key={g.code} aria-label={`Shot ${g.code}`}>
              <h3>{g.code}</h3>
              <ul className="rv-items">
                {g.items.map((it) => (
                  <li key={`${it.subject.kind}:${it.subject.id}`} className="rv-item" data-testid="queue-item" data-label={it.subject.label}>
                    <Thumb item={it} />
                    <div>
                      <div className="head">
                        <b>{it.subject.label}</b>
                        <span className="small muted">{it.subject.kind}</span>
                        {it.likely_fails && <Badge tone="flag">likely fails</Badge>}
                        {it.check && it.check.status === "done" && <span className="small muted">check {pct(it.check.score)}</span>}
                        {it.check && it.check.status === "failed" && <Badge tone="bad">check failed</Badge>}
                        <Link className="btn quiet small" href={subjectPath(project.id, it.subject.kind, it.subject.id)}>
                          Open
                        </Link>
                        <label className="small row" style={{ gap: 4 }}>
                          <input type="checkbox" checked={isPicked(it)} onChange={() => pick(it)} aria-label={`Pick ${it.subject.label} to compare`} />
                          compare
                        </label>
                      </div>
                      {it.needs_look.length > 0 && <NeedsLookBanner marks={it.needs_look} />}
                      <VerdictPanel kind={it.subject.kind} id={it.subject.id} projectId={project.id} compact onChanged={() => void load()} />
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}

      {flags.length > 0 && (
        <section style={{ marginTop: 32 }} aria-label="Open flags">
          <h3 style={{ fontSize: 15 }}>Open flags</h3>
          <ul className="rv-history" data-testid="flags">
            {flags.slice(0, 30).map((f) => (
              <li key={f.id} className="rejected">
                <Link href={subjectPath(project.id, f.subject_kind, f.subject_id)}>“{f.reason_label}”</Link>
                {f.note && ` · ${f.note}`}
                <span className="small muted">
                  {" "}
                  · {f.by?.name ? `${String(f.by.name)} · ` : ""}
                  {when(f.created_at)}
                  {f.model ? ` · ${f.model}` : ""}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
      <CompareDialog a={compare?.[0] ?? null} b={compare?.[1] ?? null} onClose={() => setCompare(null)} />
    </div>
  );
}
