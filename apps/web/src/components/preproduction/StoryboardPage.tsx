// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Storyboard: the film as cards, one per shot, grouped by scene in film order. Each card's slot shows
// the chosen keyframe, else an uploaded board frame (sketch), else an empty slot to upload one into.
// People with edit rights drag shots within a scene and drag scenes as blocks; the order is saved for
// everyone (optimistic, rolled back when the server says the list changed meanwhile).

import "./prepro.css";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type ChangeEvent, type ReactNode } from "react";
import {
  closestCenter,
  DndContext,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import { arrayMove, rectSortingStrategy, SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { EmptyState } from "@/components/EmptyState";
import { MediaImg } from "@/components/generation/MediaImg";
import { useToast } from "@/components/Toast";
import { api, ApiError } from "@/lib/api/client";
import { preproApi, shotRoutes, type Breakdown, type Shot } from "@/lib/preproduction/api";
import { useCan } from "@/lib/session/useCan";
import { TakesBadge } from "@/components/takes/TakesBadge";
import { groupShots, type SceneGroup } from "./shared";

const msg = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

export function StoryboardPage({ projectId }: { projectId: string }) {
  const pp = useMemo(() => preproApi(projectId), [projectId]);
  const say = useToast();
  const canEdit = useCan("content.edit", projectId);
  const [shots, setShots] = useState<Shot[] | null>(null);
  const [bd, setBd] = useState<Breakdown | null>(null);

  const load = useCallback(async () => {
    try {
      const [s, b] = await Promise.all([pp.shots(), pp.breakdown().catch(() => null)]);
      setShots(s);
      setBd(b);
    } catch (e) {
      say(msg(e, "Could not load the storyboard."), { bad: true });
      setShots([]);
    }
  }, [pp, say]);

  useEffect(() => {
    void load();
  }, [load]);

  const groups = useMemo(() => groupShots(shots ?? [], bd), [shots, bd]);
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 4 } }), useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }));

  const saveFailed = async (e: unknown) => {
    say(e instanceof ApiError && e.status === 409 ? "The shot list changed meanwhile; it has been reloaded." : msg(e, "Could not save the order."), { bad: true });
    await load();
  };

  const moveShot = async (g: SceneGroup, ev: DragEndEvent) => {
    if (!ev.over || ev.active.id === ev.over.id || !shots) return;
    const ids = g.shots.map((s) => s.id);
    const next = arrayMove(ids, ids.indexOf(String(ev.active.id)), ids.indexOf(String(ev.over.id)));
    const byId = new Map(shots.map((s) => [s.id, s]));
    // optimistic: rewrite this scene's run of shots in place
    const first = shots.findIndex((s) => s.id === ids[0]);
    const rest = shots.filter((s) => !ids.includes(s.id));
    setShots([...rest.slice(0, first), ...next.map((id) => byId.get(id)!), ...rest.slice(first)]);
    try {
      const r = await pp.orderShots(g.id, next);
      setShots(r.shots);
    } catch (e) {
      await saveFailed(e);
    }
  };

  const moveScene = async (ev: DragEndEvent) => {
    if (!ev.over || ev.active.id === ev.over.id || !shots) return;
    const ids = groups.map((g) => sceneDragId(g));
    const next = arrayMove(groups, ids.indexOf(String(ev.active.id)), ids.indexOf(String(ev.over.id)));
    setShots(next.flatMap((g) => g.shots));
    // the API takes every scene of the breakdown, so scenes without shots keep their place after these
    const all = (bd?.elements ?? []).filter((e) => e.kind === "scene" && !e.removed).sort((a, b) => (a.position ?? 0) - (b.position ?? 0)).map((e) => e.id);
    const moved = next.map((g) => g.id).filter((x): x is string => !!x);
    try {
      const r = await pp.orderScenes([...moved, ...all.filter((x) => !moved.includes(x))]);
      setShots(r.shots);
      setBd(await pp.breakdown().catch(() => bd));
    } catch (e) {
      await saveFailed(e);
    }
  };

  const total = (shots ?? []).length;

  return (
    <div className="pp" data-testid="storyboard-page">
      <div className="desk full">
        <article className="page">
          <h1 className="title">Storyboard</h1>
          <p className="lede">
            {total ? `${total} shot${total === 1 ? "" : "s"} in film order.` : ""} {canEdit && total > 1 ? "Drag a card to reorder shots in its scene, or a scene by its handle." : ""}
          </p>
          {shots === null ? (
            <div aria-busy="true" />
          ) : !total ? (
            <EmptyState>
              No shots yet. <Link href={`/p/${encodeURIComponent(projectId)}/shots`}>Create them from the scene cards.</Link>
            </EmptyState>
          ) : (
            <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={moveScene}>
              <SortableContext items={groups.map(sceneDragId)} strategy={verticalListSortingStrategy}>
                {groups.map((g) => (
                  <SceneBlock key={sceneDragId(g)} g={g} canEdit={canEdit && g.id !== null}>
                    <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={(ev) => moveShot(g, ev)}>
                      <SortableContext items={g.shots.map((s) => s.id)} strategy={rectSortingStrategy}>
                        <div className="sb-cards" data-testid="sb-cards">
                          {g.shots.map((s) => (
                            <ShotCard key={s.id} projectId={projectId} shot={s} canEdit={canEdit} onChange={load} />
                          ))}
                        </div>
                      </SortableContext>
                    </DndContext>
                  </SceneBlock>
                ))}
              </SortableContext>
            </DndContext>
          )}
        </article>
      </div>
    </div>
  );
}

const sceneDragId = (g: SceneGroup) => `scene:${g.id ?? "none"}`;

function SceneBlock({ g, canEdit, children }: { g: SceneGroup; canEdit: boolean; children: ReactNode }) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({ id: sceneDragId(g), disabled: !canEdit });
  const seconds = g.shots.reduce((t, s) => t + s.seconds, 0);
  return (
    <section
      ref={setNodeRef}
      className="sb-scene"
      data-scene={g.number}
      style={{ transform: CSS.Translate.toString(transform), transition, opacity: isDragging ? 0.6 : 1 }}
      aria-label={`Scene ${g.number} ${g.heading}`.trim()}
    >
      <header>
        <h3>
          {canEdit && (
            <button ref={setActivatorNodeRef} className="scene-handle" type="button" aria-label={`Move scene ${g.number}`} {...attributes} {...listeners}>
              ⠿
            </button>
          )}
          {g.number && `${g.number}. `}
          {g.heading}
        </h3>
        <span className="hint">
          {g.shots.length} shot{g.shots.length === 1 ? "" : "s"} · {Math.round(seconds)} s
        </span>
      </header>
      {children}
    </section>
  );
}

function ShotCard({ projectId, shot, canEdit, onChange }: { projectId: string; shot: Shot; canEdit: boolean; onChange: () => Promise<void> }) {
  const say = useToast();
  const r = useMemo(() => shotRoutes(projectId, shot.id), [projectId, shot.id]);
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({ id: shot.id, disabled: !canEdit });
  const [keyframeMedia, setKeyframeMedia] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (shot.slot !== "keyframe") return;
    let live = true;
    api
      .get<{ media_id: string | null; chosen: boolean }[]>(`/shots/${encodeURIComponent(shot.id)}/keyframes`)
      .then((ks) => live && setKeyframeMedia(ks.find((k) => k.chosen)?.media_id ?? null))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [shot.id, shot.slot]);

  const upload = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setBusy(true);
    try {
      const m = await preproApi(projectId).upload(file);
      await r.boardFrame(m.id);
      say(`Board frame added to shot ${shot.code}.`);
      await onChange();
    } catch (err) {
      say(msg(err, "Could not add the board frame."), { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const media = shot.slot === "keyframe" ? keyframeMedia : shot.slot === "board_frame" ? shot.board_frame_media_id : null;

  return (
    <div
      ref={setNodeRef}
      className="sb-card"
      data-shot={shot.code}
      data-needs-look={shot.needs_look}
      style={{ transform: CSS.Translate.toString(transform), transition, zIndex: isDragging ? 5 : undefined, opacity: isDragging ? 0.85 : 1 }}
    >
      {canEdit && (
        <button ref={setActivatorNodeRef} className="handle" type="button" aria-label={`Move shot ${shot.code}`} {...attributes} {...listeners}>
          ⠿
        </button>
      )}
      <div className={`slot${shot.slot === "empty" ? " empty" : ""}`} data-slot={shot.slot}>
        {shot.slot === "empty" ? (
          canEdit ? (
            <label className="btn small" aria-busy={busy || undefined}>
              Upload a sketch
              <input type="file" accept="image/*" className="sr-only" aria-label={`Board frame for ${shot.code}`} onChange={upload} />
            </label>
          ) : (
            <span>No frame yet</span>
          )
        ) : (
          <>
            <MediaImg id={media} alt={`${shot.code} ${shot.slot === "keyframe" ? "keyframe" : "board frame"}`} />
            <span className="slot-label">{shot.slot === "keyframe" ? "keyframe" : "board frame"}</span>
          </>
        )}
      </div>
      <div className="body">
        <div style={{ display: "flex", justifyContent: "space-between", gap: 6 }}>
          <Link className="code" href={r.href}>
            {shot.code}
          </Link>
          <span className="hint" style={{ margin: 0 }}>
            {shot.seconds} s · {shot.status}
          </span>
        </div>
        <div>{shot.action}</div>
        <TakesBadge projectId={projectId} shotId={shot.id} />
        {shot.needs_look && <div className="warn">Needs a look: the scene card has a newer plan.</div>}
      </div>
    </div>
  );
}
