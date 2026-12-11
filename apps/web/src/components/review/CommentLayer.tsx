// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./review.css";
import "@/components/generation/generation.css";
import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as RPointerEvent } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { when, type Stroke } from "@/lib/api/review";
import { FramePlayer, timecode, type FramePlayerHandle } from "./FramePlayer";

/** A comment as both the team API and the client link return it (the team one carries more). */
export interface Thread {
  id: string;
  frame: number | null;
  x: number | null;
  y: number | null;
  body: string;
  drawing: Record<string, unknown>[] | null;
  parent_id: string | null;
  author: string;
  client?: boolean;
  created_at: string;
  resolved_at?: string | null;
  task?: { id?: string; title?: string; state?: string; assignee?: { name?: string } | null; due_on?: string | null } | null;
  replies: Thread[];
}

export interface NewComment {
  body: string;
  frame: number | null;
  x: number | null;
  y: number | null;
  drawing: Stroke[] | null;
  parent_id: string | null;
}

export interface TaskDraft {
  title: string;
  assignee_id: string | null;
  due_on: string | null;
}

/** Where comments come from and go: the team API for a subject, or a client link session. */
export interface CommentSource {
  key: string;
  load: () => Promise<{ open: Thread[]; resolved: Thread[]; previous?: { label?: string; href?: string; count?: number } | null }>;
  create: (c: NewComment) => Promise<void>;
  resolve?: (id: string, resolved: boolean) => Promise<void>;
  toTask?: (id: string, t: TaskDraft) => Promise<void>;
  /** People a task can be assigned to. */
  assignees?: { id: string; name: string }[];
  canComment: boolean;
}

const INK = "#f3c53a";

function strokesOf(d: Record<string, unknown>[] | null | undefined): Stroke[] {
  return (d ?? []).filter((s) => Array.isArray((s as { points?: unknown }).points)) as unknown as Stroke[];
}

/** Drop points closer than ~0.4% of the frame to the previous one: a drawing stays small. */
function simplify(pts: [number, number][]): [number, number][] {
  const out: [number, number][] = [];
  for (const p of pts) {
    const q = out[out.length - 1];
    if (!q || Math.hypot(p[0] - q[0], p[1] - q[1]) > 0.004) out.push(p);
  }
  return out.slice(0, 500);
}

const clamp = (v: number) => Math.min(1, Math.max(0, v));

/**
 * A player with a comment layer: pin a comment at the current frame (and a point), draw on the frame in
 * 0..1 coordinates (an SVG over the picture, so it lines up at any size), threads with replies, resolve
 * and reopen, and turn a comment into a task. Opening a comment seeks the player to its frame.
 */
export function CommentLayer({
  source,
  src,
  isVideo,
  fps,
  alt,
  caption,
}: {
  source: CommentSource;
  src: string | null | undefined;
  isVideo: boolean;
  fps?: number | null;
  alt: string;
  caption?: string;
}) {
  const say = useToast();
  const player = useRef<FramePlayerHandle>(null);
  const svg = useRef<SVGSVGElement>(null);
  const [data, setData] = useState<{ open: Thread[]; resolved: Thread[]; previous?: { label?: string; href?: string; count?: number } | null } | null>(null);
  const [frame, setFrame] = useState<number | null>(isVideo ? 0 : null);
  const [selected, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState<"open" | "resolved">("open");
  // composing
  const [body, setBody] = useState("");
  const [tool, setTool] = useState<"point" | "draw" | null>(null);
  const [point, setPoint] = useState<[number, number] | null>(null);
  const [strokes, setStrokes] = useState<Stroke[]>([]);
  const live = useRef<[number, number][] | null>(null);
  const [, force] = useState(0);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    try {
      setData(await source.load());
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load comments.", { bad: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source.key]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const all = useMemo(() => [...(data?.open ?? []), ...(data?.resolved ?? [])], [data]);
  const current = all.find((c) => c.id === selected) ?? null;
  const composing = body.length > 0 || point !== null || strokes.length > 0 || tool !== null;

  const open = (c: Thread) => {
    setSelected(c.id);
    if (c.frame !== null && isVideo) player.current?.seekFrame(c.frame);
  };

  // ---- drawing on the frame ----------------------------------------------------------------------
  const at = (e: RPointerEvent<SVGSVGElement>): [number, number] => {
    const r = svg.current!.getBoundingClientRect();
    return [clamp((e.clientX - r.left) / r.width), clamp((e.clientY - r.top) / r.height)];
  };
  const down = (e: RPointerEvent<SVGSVGElement>) => {
    if (!tool) return;
    e.preventDefault();
    setSelected(null);
    if (tool === "point") {
      setPoint(at(e));
      return;
    }
    svg.current?.setPointerCapture(e.pointerId);
    live.current = [at(e)];
    force((n) => n + 1);
  };
  const move = (e: RPointerEvent<SVGSVGElement>) => {
    if (tool !== "draw" || !live.current) return;
    live.current.push(at(e));
    force((n) => n + 1);
  };
  const up = () => {
    if (tool !== "draw" || !live.current) return;
    const pts = simplify(live.current);
    live.current = null;
    if (pts.length) {
      setStrokes((s) => [...s, { kind: "line", points: pts, color: INK, width: 0.006 }]);
      if (!point) setPoint(pts[0]);
    }
    force((n) => n + 1);
  };

  const reset = () => {
    setBody("");
    setPoint(null);
    setStrokes([]);
    setTool(null);
  };

  const post = async () => {
    if (!body.trim()) return;
    setBusy(true);
    try {
      await source.create({
        body: body.trim(),
        frame: isVideo ? (player.current?.frame() ?? frame ?? 0) : null,
        x: point ? point[0] : null,
        y: point ? point[1] : null,
        drawing: strokes.length ? strokes : null,
        parent_id: null,
      });
      reset();
      setTab("open");
      await reload();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not post the comment.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  // What the frame shows: the comment being written, else the one opened, else pins of open comments here.
  const shownStrokes = composing ? strokes : strokesOf(current?.drawing);
  const pins = composing
    ? []
    : (data?.open ?? []).filter((c) => c.x !== null && c.y !== null && (!isVideo || c.frame === frame || c.id === selected));
  if (current && !composing && current.x !== null && !pins.some((p) => p.id === current.id)) pins.push(current);
  const number = (c: Thread) => all.indexOf(c) + 1;

  const overlay = (
    <>
      <svg
        ref={svg}
        className={`rv-overlay${tool === "draw" ? " drawing" : tool === "point" ? " pinning" : ""}`}
        viewBox="0 0 1 1"
        preserveAspectRatio="none"
        data-testid="drawing-layer"
        aria-hidden={!tool}
        onPointerDown={down}
        onPointerMove={move}
        onPointerUp={up}
        onPointerCancel={up}
        style={{ pointerEvents: tool ? "auto" : "none" }}
      >
        {shownStrokes.map((s, i) => (
          <polyline
            key={i}
            className="stroke"
            data-testid="stroke"
            points={s.points.map((p) => p.join(",")).join(" ")}
            stroke={s.color ?? INK}
            strokeWidth={3}
            vectorEffect="non-scaling-stroke"
          />
        ))}
        {live.current && (
          <polyline className="stroke" points={live.current.map((p) => p.join(",")).join(" ")} stroke={INK} strokeWidth={3} vectorEffect="non-scaling-stroke" />
        )}
      </svg>
      {composing && point && <span className="rv-pin draft" style={{ left: `${point[0] * 100}%`, top: `${point[1] * 100}%` }} aria-hidden />}
      {pins.map((c) => (
        <button
          key={c.id}
          type="button"
          className="rv-pin"
          data-testid="pin"
          aria-current={c.id === selected ? "true" : undefined}
          aria-label={`Comment ${number(c)}`}
          style={{ left: `${(c.x ?? 0) * 100}%`, top: `${(c.y ?? 0) * 100}%` }}
          onClick={() => open(c)}
        >
          {number(c)}
        </button>
      ))}
    </>
  );

  const list = tab === "open" ? data?.open ?? [] : data?.resolved ?? [];

  return (
    <div className="rv-cl">
      <FramePlayer ref={player} src={src} isVideo={isVideo} fps={fps} alt={alt} caption={caption} overlay={overlay} onFrame={setFrame} testId="review-player" />

      <section className="rv-comments ws-panel" aria-label="Comments">
        <h3>Comments</h3>
        {source.canComment && (
          <div className="rv-compose">
            <textarea
              aria-label="New comment"
              rows={2}
              placeholder={isVideo ? `Note on frame ${frame ?? 0}…` : "What should change here?"}
              value={body}
              onChange={(e) => setBody(e.target.value)}
            />
            <div className="row rv-tools">
              <Button size="small" aria-pressed={tool === "point"} onClick={() => setTool(tool === "point" ? null : "point")}>
                Point
              </Button>
              <Button size="small" aria-pressed={tool === "draw"} onClick={() => setTool(tool === "draw" ? null : "draw")}>
                Draw
              </Button>
              {(strokes.length > 0 || point) && (
                <Button size="small" variant="quiet" onClick={() => (setStrokes([]), setPoint(null))}>
                  Clear marks
                </Button>
              )}
              <span className="small muted">
                {isVideo ? `on frame ${frame ?? 0}` : ""}
                {tool === "point" ? " · click the picture" : tool === "draw" ? " · drag on the picture" : ""}
              </span>
              <span style={{ flex: 1 }} />
              {composing && (
                <Button size="small" variant="quiet" onClick={reset}>
                  Cancel
                </Button>
              )}
              <Button size="small" variant="primary" onClick={() => void post()} busy={busy} disabled={!body.trim()}>
                Comment
              </Button>
            </div>
          </div>
        )}

        <div className="row small" role="tablist" aria-label="Comment lists">
          <button type="button" role="tab" className="btn quiet small" aria-selected={tab === "open"} onClick={() => setTab("open")}>
            Open ({data?.open.length ?? 0})
          </button>
          <button type="button" role="tab" className="btn quiet small" aria-selected={tab === "resolved"} onClick={() => setTab("resolved")}>
            Resolved ({data?.resolved.length ?? 0})
          </button>
        </div>

        {list.length === 0 ? (
          <p className="hint small">{tab === "open" ? "No open comments." : "Nothing resolved yet."}</p>
        ) : (
          <ul className="rv-thread" data-testid={`comments-${tab}`}>
            {list.map((c) => (
              <ThreadItem
                key={c.id}
                c={c}
                n={number(c)}
                fps={fps}
                isVideo={isVideo}
                selected={c.id === selected}
                source={source}
                onOpen={() => open(c)}
                onChanged={reload}
              />
            ))}
          </ul>
        )}
        {data?.previous && (
          <p className="hint small" data-testid="previous-comments">
            The earlier version has comments
            {data.previous.count ? ` (${data.previous.count})` : ""}:{" "}
            {data.previous.href ? <a href={data.previous.href}>{data.previous.label ?? "open it"}</a> : data.previous.label}
          </p>
        )}
      </section>
    </div>
  );
}

function ThreadItem({
  c,
  n,
  fps,
  isVideo,
  selected,
  source,
  onOpen,
  onChanged,
}: {
  c: Thread;
  n: number;
  fps?: number | null;
  isVideo: boolean;
  selected: boolean;
  source: CommentSource;
  onOpen: () => void;
  onChanged: () => Promise<void>;
}) {
  const say = useToast();
  const [reply, setReply] = useState<string | null>(null);
  const [task, setTask] = useState<TaskDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<void>, fail: string) => {
    setBusy(true);
    try {
      await fn();
      await onChanged();
    } catch (e) {
      say(e instanceof Error ? e.message : fail, { bad: true });
    } finally {
      setBusy(false);
    }
  };
  const where = c.frame !== null && isVideo ? `Frame ${c.frame} · ${timecode(c.frame, fps || 24)}` : c.x !== null ? "On the picture" : "Whole frame";

  return (
    <li aria-current={selected ? "true" : undefined} data-testid="comment">
      <div className="meta">
        <button type="button" className="btn quiet small" onClick={onOpen} aria-label={`Open comment ${n}: ${c.body.slice(0, 40)}`}>
          #{n} · {where}
        </button>
        <span>{c.author}</span>
        {c.client && <Badge tone="flag">client</Badge>}
        <span>{when(c.created_at)}</span>
        {c.drawing && c.drawing.length > 0 && <span>· drawing</span>}
      </div>
      <p className="body">{c.body}</p>
      {c.task && (
        <p className="small" data-testid="comment-task">
          Task: {c.task.title ?? "task"}
          {c.task.state ? ` · ${c.task.state}` : ""}
          {c.task.assignee?.name ? ` · ${c.task.assignee.name}` : ""}
          {c.task.due_on ? ` · due ${c.task.due_on}` : ""}
        </p>
      )}
      {c.replies.length > 0 && (
        <ul className="replies">
          {c.replies.map((r) => (
            <li key={r.id}>
              <span className="meta">
                {r.author} · {when(r.created_at)}
              </span>
              <p className="body">{r.body}</p>
            </li>
          ))}
        </ul>
      )}
      <div className="row">
        {source.canComment && reply === null && (
          <Button size="small" variant="quiet" onClick={() => setReply("")}>
            Reply
          </Button>
        )}
        {source.resolve && (
          <Button
            size="small"
            variant="quiet"
            busy={busy}
            onClick={() => void run(() => source.resolve!(c.id, !c.resolved_at), "Could not change it.")}
          >
            {c.resolved_at ? "Reopen" : "Resolve"}
          </Button>
        )}
        {source.toTask && !c.task && task === null && (
          <Button size="small" variant="quiet" onClick={() => setTask({ title: c.body.slice(0, 120), assignee_id: null, due_on: null })}>
            Make task
          </Button>
        )}
      </div>
      {reply !== null && (
        <div className="rv-reply">
          <textarea aria-label="Reply" rows={2} value={reply} onChange={(e) => setReply(e.target.value)} />
          <div className="row">
            <Button
              size="small"
              variant="primary"
              busy={busy}
              disabled={!reply.trim()}
              onClick={() =>
                void run(async () => {
                  await source.create({ body: reply.trim(), frame: c.frame, x: null, y: null, drawing: null, parent_id: c.id });
                  setReply(null);
                }, "Could not reply.")
              }
            >
              Send reply
            </Button>
            <Button size="small" variant="quiet" onClick={() => setReply(null)}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      {task && source.toTask && (
        <div className="rv-task" role="group" aria-label="New task">
          <label htmlFor={`t-${c.id}`}>Title</label>
          <input id={`t-${c.id}`} value={task.title} onChange={(e) => setTask({ ...task, title: e.target.value })} />
          <label htmlFor={`a-${c.id}`}>Assignee</label>
          <select id={`a-${c.id}`} value={task.assignee_id ?? ""} onChange={(e) => setTask({ ...task, assignee_id: e.target.value || null })}>
            <option value="">Nobody yet</option>
            {(source.assignees ?? []).map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
          <label htmlFor={`d-${c.id}`}>Due</label>
          <input id={`d-${c.id}`} type="date" value={task.due_on ?? ""} onChange={(e) => setTask({ ...task, due_on: e.target.value || null })} />
          <span />
          <div className="row">
            <Button
              size="small"
              variant="primary"
              busy={busy}
              disabled={!task.title.trim()}
              onClick={() =>
                void run(async () => {
                  await source.toTask!(c.id, task);
                  setTask(null);
                  say("Task created.");
                }, "Could not make the task.")
              }
            >
              Create task
            </Button>
            <Button size="small" variant="quiet" onClick={() => setTask(null)}>
              Cancel
            </Button>
          </div>
        </div>
      )}
    </li>
  );
}
