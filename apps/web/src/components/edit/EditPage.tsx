// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Edit tab (edit-and-delivery 6.1-6.3, screen 07-edit). The cut is the server's timeline document; every change
// is a list of edit operations saved as a new version (POST /timelines/{id}/edits). Undo and redo restore an
// earlier version, which the server saves as a newer one, so nothing is lost. People without `timeline.edit`
// (and guests, who get only the shots shared with them) see the cut read-only.

import "./edit.css";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent, type PointerEvent as RPointerEvent } from "react";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Dialog } from "@/components/Dialog";
import { JobProgress } from "@/components/JobProgress";
import { useToast } from "@/components/Toast";
import { api, ApiError } from "@/lib/api/client";
import {
  clipAt,
  clipEnd,
  clipLen,
  docLength,
  docOf,
  fpsOf,
  LOUDNESS,
  picture,
  seconds,
  sourceKey,
  timecode,
  TRACK_LABEL,
  type Clip,
  type EditOp,
  type RenderOut,
  type TimelineOut,
  type TimelineVersion,
  type Track,
} from "@/lib/api/edit";
import { useProject } from "@/components/board/ProjectShell";
import { pid } from "@/lib/projects";
import { useCan } from "@/lib/session/useCan";
import { SequencePlayer, type PlayerHandle } from "./SequencePlayer";
import { thumbStyle, useMedia, type SourceMedia } from "./useMedia";
import { UpscaleDialog, UpscaleSwitch, useUpscales, type Upscale } from "./Upscale";

interface Assembled {
  timeline: TimelineOut;
  changed: boolean;
  added: string[];
  missing: string[];
  off_beat: string[];
}

const ZOOMS = [1, 2, 3, 4, 6, 8]; // pixels per frame

export function EditPage() {
  const projectId = useProject().project.id;
  const say = useToast();
  const canEdit = useCan("timeline.edit", projectId);
  const canRun = useCan("generation.run", projectId);
  const [t, setT] = useState<TimelineOut | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [frame, setFrame] = useState(0);
  const [sel, setSel] = useState<string | null>(null);
  const [zoom, setZoom] = useState(2);
  const [undo, setUndo] = useState<number[]>([]);
  const [redo, setRedo] = useState<number[]>([]);
  const [busy, setBusy] = useState(false);
  const [versionsOpen, setVersionsOpen] = useState(false);
  const [upscaleOpen, setUpscaleOpen] = useState(false);
  const [renderJob, setRenderJob] = useState<string | null>(null);
  const [renderPurpose, setRenderPurpose] = useState<"preview" | "master">("preview");
  const [renders, setRenders] = useState<RenderOut[]>([]);
  const player = useRef<PlayerHandle>(null);

  const doc = t ? docOf(t) : null;
  const media = useMedia(t, doc);
  const upscales = useUpscales(t?.id ?? null);
  const fps = doc ? fpsOf(doc) : 24;
  const length = doc ? docLength(doc) : 0;
  const base = `/p/${pid(projectId)}`;

  const load = useCallback(async () => {
    try {
      setT(await api.get<TimelineOut>(`/projects/${pid(projectId)}/timeline`));
    } catch (e) {
      setFailed(e instanceof ApiError && e.status === 404 ? "This project has no cut you can see." : e instanceof Error ? e.message : "Could not load the cut.");
    }
  }, [projectId]);

  const loadRenders = useCallback(async (id: string) => {
    try {
      setRenders(await api.get<RenderOut[]>(`/timelines/${id}/renders`));
    } catch {
      setRenders([]);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    if (t?.id) void loadRenders(t.id);
  }, [t?.id, loadRenders]);

  const selected = useMemo(() => {
    if (!doc || !sel) return null;
    for (const tr of doc.tracks) {
      const c = tr.clips.find((x) => x.id === sel);
      if (c) return { track: tr, clip: c };
    }
    return null;
  }, [doc, sel]);

  /** Save ops as a new version; undo goes back to the version they were made on. */
  const send = useCallback(
    async (ops: EditOp[], note: string) => {
      if (!t || busy) return;
      setBusy(true);
      try {
        const next = await api.post<TimelineOut>(`/timelines/${t.id}/edits`, { base_version: t.version, ops, note, via: "editor" });
        setUndo((u) => [...u, t.version]);
        setRedo([]);
        setT(next);
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) {
          say("Someone saved a newer version; this is it now. Make your change again.", { bad: true });
          await load();
        } else say(e instanceof Error ? e.message : "Could not save the change.", { bad: true });
      } finally {
        setBusy(false);
      }
    },
    [t, busy, say, load],
  );

  /** Switch a clip between its original take and its upscaled version (a new version of the cut). */
  const switchUpscale = useCallback(
    async (u: Upscale, use: "upscaled" | "original") => {
      if (!t || busy) return;
      setBusy(true);
      try {
        const next = await api.post<TimelineOut>(`/upscales/${u.id}/use`, { use, base_version: t.version });
        setUndo((s) => [...s, t.version]);
        setRedo([]);
        setT(next);
        say(use === "upscaled" ? `${u.clip_id} now plays the upscaled take.` : `${u.clip_id} is back on the original take.`);
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) await load();
        say(e instanceof Error ? e.message : "Could not switch the take.", { bad: true });
      } finally {
        setBusy(false);
      }
    },
    [t, busy, say, load],
  );

  const restore = useCallback(
    async (version: number, why: "undo" | "redo" | "restore") => {
      if (!t || busy) return;
      setBusy(true);
      try {
        const next = await api.post<TimelineOut>(`/timelines/${t.id}/restore`, { version, base_version: t.version });
        if (why === "undo") {
          setUndo((u) => u.slice(0, -1));
          setRedo((r) => [...r, t.version]);
        } else if (why === "redo") {
          setRedo((r) => r.slice(0, -1));
          setUndo((u) => [...u, t.version]);
        } else {
          setUndo((u) => [...u, t.version]);
          setRedo([]);
        }
        setT(next);
        say(`Version ${version} restored as version ${next.version}.`);
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) await load();
        say(e instanceof Error ? e.message : "Could not restore.", { bad: true });
      } finally {
        setBusy(false);
      }
    },
    [t, busy, say, load],
  );

  const doUndo = () => undo.length && void restore(undo[undo.length - 1], "undo");
  const doRedo = () => redo.length && void restore(redo[redo.length - 1], "redo");

  const split = () => {
    if (!doc) return;
    const tr = selected?.track ?? picture(doc);
    const c = clipAt(tr, frame);
    if (!c || frame <= c.at) return say("Put the playhead inside a clip to split it.", { bad: true });
    void send([{ op: "split", clip: c.id, frame }], `Split ${c.id}`);
  };
  const remove = () => {
    if (!selected) return;
    void send([{ op: "delete", clip: selected.clip.id, ripple: selected.track.kind === "video" }], `Deleted ${selected.clip.id}`);
    setSel(null);
  };
  const step = (n: number) => setFrame((f) => Math.min(Math.max(0, f + n), Math.max(0, length - 1)));

  // Keyboard: Space/K/L play and pause, J back a second, arrows a frame (Shift a second), S split, Delete,
  // Ctrl/Cmd+Z undo, Shift+Ctrl/Cmd+Z redo. Not while typing in a field.
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable)) return;
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (!canEdit) return;
        return void (e.shiftKey ? doRedo() : doUndo());
      }
      if (mod) return;
      switch (e.key) {
        case " ":
          e.preventDefault();
          return player.current?.toggle();
        case "k":
        case "K":
          return player.current?.pause();
        case "l":
        case "L":
          return void player.current?.play();
        case "j":
        case "J":
          player.current?.pause();
          return step(-Math.round(fps));
        case "ArrowLeft":
          e.preventDefault();
          return step(e.shiftKey ? -Math.round(fps) : -1);
        case "ArrowRight":
          e.preventDefault();
          return step(e.shiftKey ? Math.round(fps) : 1);
        case "s":
        case "S":
          return canEdit && split();
        case "Delete":
        case "Backspace":
          return canEdit && remove();
      }
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  });

  const assemble = async () => {
    if (!t) return;
    setBusy(true);
    try {
      const r = await api.post<Assembled>(`/projects/${pid(projectId)}/timeline/assemble`, { base_version: t.version });
      if (r.changed) setUndo((u) => (t.version ? [...u, t.version] : u));
      setT(r.timeline);
      const bits = [
        r.changed ? `Added ${r.added.length ? r.added.join(", ") : "music"}.` : "Nothing new to add.",
        r.missing.length ? `No approved take yet: ${r.missing.join(", ")}.` : "",
        r.off_beat.length ? `Off the beat: ${r.off_beat.join(", ")}.` : "",
      ];
      say(bits.filter(Boolean).join(" "));
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not assemble.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  // preview: the proxies at review size; master: the originals at the timeline's full size (edit-and-delivery 9.1)
  const startRender = async (purpose: "preview" | "master") => {
    if (!t) return;
    try {
      const r = await api.post<RenderOut>(`/timelines/${t.id}/renders`, { purpose, version: t.version });
      setRenderPurpose(purpose);
      setRenderJob(r.job_id);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not start the render.", { bad: true });
    }
  };

  if (failed)
    return (
      <div className="wide ed">
        <h2 className="sec">Edit</h2>
        <p className="err" role="alert">
          {failed}
        </p>
      </div>
    );
  if (!t || !doc) return <div className="wide" aria-busy="true" />;

  const empty = length === 0;
  const preview = renders.find((r) => r.purpose === "preview" && r.state === "ready" && r.media);
  const master = renders.find((r) => r.purpose === "master" && r.state === "ready" && r.media);

  return (
    <div className="wide ed">
      <h2 className="sec">Edit</h2>
      <p className="lede2">
        Approved takes arrive here already in script order. Trim by hand: drag a clip onto another to move it, drag its ends to trim, S splits at the
        playhead. Every change is saved as a new version you can go back to. Rendering runs on the server.
      </p>

      {empty && (
        <Card>
          <p>
            Nothing on the timeline yet.{" "}
            {canEdit ? "Assemble puts every approved take in shot order, with the chosen music." : "The cut appears here once the editor assembles it."}
          </p>
          {canEdit && (
            <Button variant="primary" onClick={assemble} busy={busy}>
              Assemble
            </Button>
          )}
        </Card>
      )}

      {!empty && (
        <Card padded className="ed-desk">
          <SequencePlayer ref={player} doc={doc} urls={media.urls} frame={frame} onFrame={setFrame} />
          <div className="transport">
            <Button size="small" onClick={() => player.current?.toggle()} aria-label="Play or pause">
              Play / Pause
            </Button>
            <Button size="small" variant="quiet" onClick={() => step(-1)} aria-label="Back one frame">
              ◀ 1f
            </Button>
            <Button size="small" variant="quiet" onClick={() => step(1)} aria-label="Forward one frame">
              1f ▶
            </Button>
            {canEdit && (
              <>
                <Button size="small" onClick={split} disabled={busy}>
                  Split
                </Button>
                <Button size="small" onClick={remove} disabled={busy || !selected}>
                  Delete
                </Button>
                <Button size="small" onClick={doUndo} disabled={busy || !undo.length}>
                  Undo
                </Button>
                <Button size="small" onClick={doRedo} disabled={busy || !redo.length}>
                  Redo
                </Button>
              </>
            )}
            <span className="spacer" />
            <label className="small muted">
              Zoom{" "}
              <input type="range" min={0} max={ZOOMS.length - 1} value={ZOOMS.indexOf(zoom)} onChange={(e) => setZoom(ZOOMS[Number(e.target.value)])} aria-label="Zoom" />
            </label>
          </div>
          <Timeline
            tracks={doc.tracks}
            fps={fps}
            zoom={zoom}
            frame={frame}
            sel={sel}
            looks={t.needs_look}
            urls={media.urls}
            sources={media.sources}
            canEdit={canEdit && !busy}
            onSelect={(c) => {
              setSel(c.id);
              setFrame(c.at);
            }}
            onSeek={setFrame}
            onEdit={send}
          />
          <p className="powered" data-testid="running-length">
            Running length {seconds(length, fps)} ({t.timecode}) · version {t.version}
            {t.note ? ` · ${t.note}` : ""}
          </p>
        </Card>
      )}

      <div className="two" style={{ marginTop: 24 }}>
        <div>
          {selected && (
            <Inspector
              key={selected.clip.id + t.version}
              projectBase={base}
              track={selected.track}
              clip={selected.clip}
              fps={fps}
              look={t.needs_look[selected.clip.id]}
              takeLabel={selected.clip.source.type === "take" ? media.labels[selected.clip.source.take_id] : undefined}
              canEdit={canEdit && !busy}
              onEdit={send}
              upscale={<UpscaleSwitch clip={selected.clip} ups={upscales.ups} canEdit={canEdit && !busy} onUse={(u, use) => void switchUpscale(u, use)} />}
            />
          )}
        </div>
        <aside>
          <Card title="Cut">
            <div className="row">
              {canEdit && !empty && (
                <Button onClick={assemble} busy={busy}>
                  Assemble
                </Button>
              )}
              {canEdit && !empty && (
                <Button onClick={() => void startRender("preview")} disabled={!!renderJob}>
                  Render preview
                </Button>
              )}
              {canEdit && !empty && (
                <Button onClick={() => void startRender("master")} disabled={!!renderJob}>
                  Render master
                </Button>
              )}
              {canEdit && canRun && !empty && <Button onClick={() => setUpscaleOpen(true)}>Upscale…</Button>}
              <Button variant="quiet" onClick={() => setVersionsOpen(true)}>
                Versions
              </Button>
            </div>
            {renderJob && (
              <JobProgress
                key={renderJob}
                jobId={renderJob}
                title={renderPurpose === "master" ? "Master render" : "Preview render"}
                onDone={(s) => {
                  setRenderJob(null);
                  void loadRenders(t.id);
                  say(s === "succeeded" ? (renderPurpose === "master" ? "Master rendered." : "Preview rendered.") : `The render ${s}.`, { bad: s !== "succeeded" });
                }}
              />
            )}
            {preview?.media && (
              <p className="small" data-testid="preview-render">
                Preview of version {preview.version}:{" "}
                <a href={preview.media.url} download>
                  download
                </a>{" "}
                <span className="muted">{LOUDNESS(preview)}</span>
              </p>
            )}
            {master?.media && (
              <p className="small" data-testid="master-render">
                Master of version {master.version}:{" "}
                <a href={master.media.url} download>
                  download
                </a>{" "}
                <span className="muted">{LOUDNESS(master)}</span>
              </p>
            )}
          </Card>
        </aside>
      </div>

      {doc && (
        <UpscaleDialog
          open={upscaleOpen}
          timeline={t}
          clips={doc.tracks.filter((tr) => tr.kind === "video").flatMap((tr) => tr.clips.filter((c) => c.source.type === "take"))}
          selected={sel}
          onClose={() => setUpscaleOpen(false)}
          onStarted={(n) => {
            setUpscaleOpen(false);
            void upscales.reload();
            say(`Upscaling ${n} clip${n === 1 ? "" : "s"}. The cut keeps the original until you switch it in the inspector.`);
          }}
        />
      )}
      <VersionsDialog open={versionsOpen} timeline={t} canEdit={canEdit} onClose={() => setVersionsOpen(false)} onRestore={(v) => restore(v, "restore")} />
      <p className="small muted" style={{ marginTop: 18 }}>
        <Link href={`${base}/delivery`}>Delivery</Link> renders the masters for each platform from a version of this cut.
      </p>
    </div>
  );
}

// ------------------------------------------------------------------------------------------------ timeline

interface TimelineProps {
  tracks: Track[];
  fps: number;
  zoom: number;
  frame: number;
  sel: string | null;
  looks: TimelineOut["needs_look"];
  urls: Record<string, string | null>;
  sources: Record<string, SourceMedia>;
  canEdit: boolean;
  onSelect: (c: Clip) => void;
  onSeek: (f: number) => void;
  onEdit: (ops: EditOp[], note: string) => Promise<void>;
}

function Timeline({ tracks, fps, zoom, frame, sel, looks, urls, sources, canEdit, onSelect, onSeek, onEdit }: TimelineProps) {
  const [dragging, setDragging] = useState<string | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [trim, setTrim] = useState<{ clip: string; edge: "in" | "out"; x0: number; df: number } | null>(null);
  const end = Math.max(1, ...tracks.map((t) => t.clips.reduce((m, c) => Math.max(m, clipEnd(c)), 0)));
  const width = end * zoom + 40;

  const onTrimDown = (e: RPointerEvent, clip: Clip, edge: "in" | "out") => {
    e.stopPropagation();
    (e.target as Element).setPointerCapture(e.pointerId);
    setTrim({ clip: clip.id, edge, x0: e.clientX, df: 0 });
  };
  const onTrimMove = (e: RPointerEvent) => trim && setTrim({ ...trim, df: Math.round((e.clientX - trim.x0) / zoom) });
  const onTrimUp = (track: Track, clip: Clip) => {
    if (!trim) return;
    const { edge, df } = trim;
    setTrim(null);
    if (!df) return;
    const ripple = track.kind === "video";
    if (edge === "in") {
      const src_in = Math.min(Math.max(0, clip.src_in + df), clip.src_out - 1);
      void onEdit([{ op: "trim", clip: clip.id, src_in, ripple }], `Trimmed the head of ${clip.id}`);
    } else {
      const src_out = Math.max(clip.src_in + 1, clip.src_out + df);
      void onEdit([{ op: "trim", clip: clip.id, src_out, ripple }], `Trimmed the tail of ${clip.id}`);
    }
  };

  const drop = (e: DragEvent, target: Clip) => {
    e.preventDefault();
    const moved = dragging;
    setDragging(null);
    setOver(null);
    if (moved && moved !== target.id) void onEdit([{ op: "move", clip: moved, before_clip: target.id }], `Moved ${moved} before ${target.id}`);
  };

  return (
    <div className="tl" data-testid="timeline">
      <div
        className="lanes"
        style={{ width }}
        onClick={(e) => {
          if ((e.target as Element).closest(".clip")) return;
          const box = (e.currentTarget as HTMLElement).getBoundingClientRect();
          onSeek(Math.max(0, Math.min(end - 1, Math.round((e.clientX - box.left) / zoom))));
        }}
      >
        {tracks.map((tr) => (
          <div key={tr.id} className={`track${tr.kind === "video" ? "" : ` audio ${tr.kind}`}`} data-track={tr.id} aria-label={`${tr.id} ${TRACK_LABEL[tr.kind]}`} role="group">
            <span className="lane-label">
              {tr.id} {TRACK_LABEL[tr.kind]}
            </span>
            {tr.clips.map((c) => {
              const live = trim?.clip === c.id ? trim : null;
              const at = live?.edge === "in" && tr.kind !== "video" ? c.at + live.df : c.at;
              const len = clipLen(c) + (live ? (live.edge === "in" ? -live.df : live.df) : 0);
              const look = looks[c.id];
              const url = tr.kind === "video" ? urls[sourceKey(c.source)] : null;
              const thumbs = tr.kind === "video" ? sources[sourceKey(c.source)]?.thumbs : null;
              const label = tr.kind === "video" ? `${c.id} ${seconds(clipLen(c), fps)}` : c.text ? `${TRACK_LABEL[tr.kind]} · ${c.text}` : `${TRACK_LABEL[tr.kind]} · ${c.id}`;
              return (
                <div
                  key={c.id}
                  role="button"
                  tabIndex={0}
                  className={`clip${over === c.id ? " drop" : ""}`}
                  data-clip={c.id}
                  data-at={c.at}
                  aria-pressed={sel === c.id}
                  aria-label={`Clip ${c.id}`}
                  style={{ left: at * zoom, width: Math.max(2, len * zoom - 2) }}
                  draggable={canEdit && tr.kind === "video" && !trim}
                  onClick={() => onSelect(c)}
                  onKeyDown={(e) => e.key === "Enter" && onSelect(c)}
                  onDragStart={(e) => {
                    e.dataTransfer.setData("text/plain", c.id);
                    e.dataTransfer.effectAllowed = "move";
                    setDragging(c.id);
                  }}
                  onDragEnd={() => {
                    setDragging(null);
                    setOver(null);
                  }}
                  onDragOver={(e) => {
                    if (!dragging || tr.kind !== "video") return;
                    e.preventDefault();
                    setOver(c.id);
                  }}
                  onDragLeave={() => setOver((o) => (o === c.id ? null : o))}
                  onDrop={(e) => drop(e, c)}
                >
                  {thumbs ? (
                    <i className="thumb" style={thumbStyle(thumbs, c.src_in / fps, 56)} aria-hidden="true" />
                  ) : (
                    url && <video src={`${url}#t=${(c.src_in + 0.5) / fps}`} muted preload="metadata" aria-hidden="true" />
                  )}
                  <span>{label}</span>
                  {look && (
                    <b className="pill flag" title={look.message} data-testid="needs-look">
                      needs a look
                    </b>
                  )}
                  {canEdit && sel === c.id && (
                    <>
                      <i
                        className="handle in"
                        aria-label={`Trim the head of ${c.id}`}
                        onPointerDown={(e) => onTrimDown(e, c, "in")}
                        onPointerMove={onTrimMove}
                        onPointerUp={() => onTrimUp(tr, c)}
                      />
                      <i
                        className="handle out"
                        aria-label={`Trim the tail of ${c.id}`}
                        onPointerDown={(e) => onTrimDown(e, c, "out")}
                        onPointerMove={onTrimMove}
                        onPointerUp={() => onTrimUp(tr, c)}
                      />
                    </>
                  )}
                </div>
              );
            })}
          </div>
        ))}
        <span className="playhead" style={{ left: frame * zoom }} aria-hidden="true" />
      </div>
    </div>
  );
}

// ----------------------------------------------------------------------------------------------- inspector

interface InspectorProps {
  projectBase: string;
  track: Track;
  clip: Clip;
  fps: number;
  look?: TimelineOut["needs_look"][string];
  takeLabel?: string;
  canEdit: boolean;
  onEdit: (ops: EditOp[], note: string) => Promise<void>;
  /** The original/upscaled switch (8.3), when the clip has upscales. */
  upscale?: React.ReactNode;
}

function Inspector({ projectBase, track, clip, fps, look, takeLabel, canEdit, onEdit, upscale }: InspectorProps) {
  const [gain, setGain] = useState(String(clip.gain_db ?? 0));
  const [fadeIn, setFadeIn] = useState(String(clip.fade_in ?? 0));
  const [fadeOut, setFadeOut] = useState(String(clip.fade_out ?? 0));
  const [srcIn, setSrcIn] = useState(String(clip.src_in));
  const [srcOut, setSrcOut] = useState(String(clip.src_out));
  const s = clip.source;
  const ripple = track.kind === "video";

  const apply = () => {
    const ops: EditOp[] = [];
    const i = Number(srcIn);
    const o = Number(srcOut);
    if (i !== clip.src_in || o !== clip.src_out) ops.push({ op: "trim", clip: clip.id, src_in: i, src_out: o, ripple });
    if (Number(gain) !== (clip.gain_db ?? 0)) ops.push({ op: "set_gain", clip: clip.id, db: Number(gain) });
    if (Number(fadeIn) !== (clip.fade_in ?? 0) || Number(fadeOut) !== (clip.fade_out ?? 0)) ops.push({ op: "set_fade", clip: clip.id, in: Number(fadeIn), out: Number(fadeOut) });
    if (ops.length) void onEdit(ops, `Changed ${clip.id} in the inspector`);
  };

  return (
    <Card title={`Clip ${clip.id}`} meta={`${track.id} ${TRACK_LABEL[track.kind]}`} className="inspector" data-testid="inspector">
      {look && (
        <p className="err" role="status" data-testid="inspector-look">
          {look.message}
        </p>
      )}
      <dl>
        <dt>Source</dt>
        <dd data-testid="inspector-source">
          {s.type === "take" ? (
            <>
              {takeLabel ?? "Take"}{" "}
              {clip.shot_id && (
                <Link href={`${projectBase}/shots/${clip.shot_id}/takes`} data-take={s.take_id}>
                  open the shot&rsquo;s takes
                </Link>
              )}
            </>
          ) : s.type === "audio_clip" ? (
            `Audio clip${clip.text ? `: “${clip.text}”` : ""}`
          ) : (
            "Asset"
          )}
        </dd>
        <dt>In / out (source)</dt>
        <dd data-testid="inspector-inout">
          {timecode(clip.src_in, fps)} – {timecode(clip.src_out, fps)} <span className="muted">({clip.src_in}–{clip.src_out})</span>
        </dd>
        <dt>On the timeline</dt>
        <dd>
          {timecode(clip.at, fps)} – {timecode(clipEnd(clip), fps)}
        </dd>
        <dt>Length</dt>
        <dd>
          {seconds(clipLen(clip), fps)} <span className="muted">({clipLen(clip)} frames)</span>
        </dd>
        {upscale}
      </dl>
      {canEdit && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            apply();
          }}
        >
          <div className="nums">
            <label className="field">
              <span className="label">In frame</span>
              <input className="input" type="number" min={0} value={srcIn} onChange={(e) => setSrcIn(e.target.value)} />
            </label>
            <label className="field">
              <span className="label">Out frame</span>
              <input className="input" type="number" min={1} value={srcOut} onChange={(e) => setSrcOut(e.target.value)} />
            </label>
            <label className="field">
              <span className="label">Gain (dB)</span>
              <input className="input" type="number" step={0.5} min={-60} max={24} value={gain} onChange={(e) => setGain(e.target.value)} />
            </label>
            <span />
            <label className="field">
              <span className="label">Fade in (frames)</span>
              <input className="input" type="number" min={0} value={fadeIn} onChange={(e) => setFadeIn(e.target.value)} />
            </label>
            <label className="field">
              <span className="label">Fade out (frames)</span>
              <input className="input" type="number" min={0} value={fadeOut} onChange={(e) => setFadeOut(e.target.value)} />
            </label>
          </div>
          <Button type="submit" size="small">
            Save clip
          </Button>
        </form>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------------------------------------ versions

/** Versions made by an agent say so (copilot-and-mcp: the server sets `via` from the caller). */
const VIA_LABEL: Record<string, string> = { copilot: "by copilot", mcp: "via Claude (MCP)" };

function VersionsDialog({ open, timeline, canEdit, onClose, onRestore }: { open: boolean; timeline: TimelineOut; canEdit: boolean; onClose: () => void; onRestore: (v: number) => void }) {
  const [vs, setVs] = useState<TimelineVersion[] | null>(null);
  useEffect(() => {
    if (!open) return;
    setVs(null);
    api
      .get<TimelineVersion[]>(`/timelines/${timeline.id}/versions`)
      .then((r) => setVs([...r].sort((a, b) => b.version - a.version)))
      .catch(() => setVs([]));
  }, [open, timeline.id, timeline.version]);
  return (
    <Dialog open={open} onClose={onClose} title="Versions of the cut">
      <div className="ed versions" data-testid="versions">
        {!vs ? (
          <p className="muted">Loading…</p>
        ) : !vs.length ? (
          <p className="muted">No saved version yet.</p>
        ) : (
          <ol>
            {vs.map((v) => (
              <li key={v.version} data-version={v.version}>
                <span>
                  <b>v{v.version}</b> {v.note || v.via} {VIA_LABEL[v.via] && <span className="pill">{VIA_LABEL[v.via]}</span>} <span className="muted small">· {v.clip_count} clips · {new Date(v.created_at).toLocaleString()}</span>
                </span>
                {v.version === timeline.version ? (
                  <span className="pill live">current</span>
                ) : (
                  canEdit && (
                    <Button
                      size="small"
                      onClick={() => {
                        onRestore(v.version);
                        onClose();
                      }}
                    >
                      Restore v{v.version}
                    </Button>
                  )
                )}
              </li>
            ))}
          </ol>
        )}
      </div>
    </Dialog>
  );
}
