// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "@/components/generation/generation.css";
import "./takes.css";
import Link from "next/link";
import { Fragment, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { CompareInArena } from "@/components/arena/CompareInArena";
import { useProject } from "@/components/board/ProjectShell";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { QuoteDialog } from "@/components/generation/QuoteDialog";
import { api, ApiError } from "@/lib/api/client";
import { refusal, SOURCE_LABEL, type PromptPart, type Quote, type Shot } from "@/lib/api/generation";
import { useCan } from "@/lib/session/useCan";
import {
  OPEN,
  RELATION_LABEL,
  secs,
  useMediaUrl,
  useTeam,
  type AnimateState,
  type ChooseResult,
  type FrameStarted,
  type PairQuoted,
  type ShotTakes,
  type TakeLineage,
  type VideoTake,
} from "./api";
import { PairPlayer } from "./PairPlayer";
import { TakeLearning } from "@/components/learning/TakeLearning";
import { RegionEditTool } from "./RegionEditTool";
import { SalvageDrawer } from "./SalvageDrawer";
import { ShotTabs } from "./ShotTabs";

/**
 * Shot workspace → Takes: animate the chosen keyframe as a pair (one quote, takes A and B), watch the pair
 * side by side, keep selects or one whole take, choose the shot's take, salvage or region-edit a take, and
 * read each take's lineage.
 */
export function TakesView({ shotId }: { shotId: string }) {
  const { project } = useProject();
  const say = useToast();
  const canRun = useCan("generation.run", project.id);
  const canEdit = useCan("takes.edit", project.id);
  const canChoose = useCan("takes.choose", project.id);
  const team = useTeam(project.id);
  const sid = encodeURIComponent(shotId);
  const [shot, setShot] = useState<Shot | null | "missing">(null);
  const [data, setData] = useState<ShotTakes | null>(null);
  const [animate, setAnimate] = useState<AnimateState | null>(null);
  const [tier, setTier] = useState<"draft" | "final">("draft");
  const [viewId, setViewId] = useState<string | null>(null);
  const [lineage, setLineage] = useState<TakeLineage | null>(null);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [tool, setTool] = useState<"salvage" | "region" | null>(null);
  const [playhead, setPlayhead] = useState(0);

  // Every load carries a number; an answer older than the newest one asked is dropped, so a slow poll
  // never puts back a state an action has already moved past.
  const seq = useRef(0);
  const load = useCallback(async () => {
    const n = ++seq.current;
    const [d, a] = await Promise.all([
      api.get<ShotTakes>(`/shots/${sid}/takes`),
      api.get<AnimateState>(`/shots/${sid}/animate`).catch(() => null),
    ]);
    if (n !== seq.current) return null;
    setData(d);
    setAnimate(a);
    return d;
  }, [sid]);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const s = await api.get<Shot>(`/shots/${sid}`);
        if (!alive) return;
        setShot(s);
        const d = await load();
        if (!alive || !d) return;
        setViewId((cur) => cur ?? d.chosen_take_id ?? d.takes[d.takes.length - 1]?.id ?? null);
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) setShot("missing");
        else if (alive) say(e instanceof Error ? e.message : "Could not load the takes.", { bad: true });
      }
    })();
    return () => {
      alive = false;
    };
  }, [sid, load, say]);

  // Follow anything generating or cutting.
  const pending = !!data && (data.takes.some((t) => OPEN.has(t.state)) || data.pairs.some((p) => OPEN.has(p.state)));
  useEffect(() => {
    if (!pending) return;
    const t = setInterval(() => void load().catch(() => undefined), 1500);
    return () => clearInterval(t);
  }, [pending, load]);

  // Lineage of the take in view (the team's; guests see the clip and its state only).
  const view = data?.takes.find((t) => t.id === viewId) ?? null;
  const viewKey = view ? `${view.id}:${view.state}:${view.chosen}` : "";
  useEffect(() => {
    if (!viewId || !team) {
      setLineage(null);
      return;
    }
    let live = true;
    api.get<TakeLineage>(`/takes/${encodeURIComponent(viewId)}`).then(
      (l) => live && setLineage(l),
      () => live && setLineage(null),
    );
    return () => {
      live = false;
    };
  }, [viewId, viewKey, team]);

  // ---- actions -----------------------------------------------------------------------------------
  const fail = (e: unknown, fallback: string) => {
    const r = e instanceof ApiError ? refusal(e.body) : {};
    say(r.message ?? (e instanceof Error ? e.message : fallback), { bad: true });
  };

  const quotePair = async () => {
    setBusy("animate");
    try {
      const r = await api.post<PairQuoted>(`/shots/${sid}/pairs/quote`, { tier, via: "app" });
      if (r.started) {
        say("Takes A and B queued.");
        await load();
      } else setQuote(r.quote);
    } catch (e) {
      fail(e, "Could not quote the pair.");
      await load().catch(() => undefined);
    } finally {
      setBusy(null);
    }
  };

  const choose = async (t: VideoTake) => {
    setBusy("choose");
    try {
      const r = await api.post<ChooseResult>(`/shots/${sid}/takes/${t.id}/choose`);
      say(`${t.label} is ${shotCode}'s take${r.saved_by.length ? ` (saved by ${r.saved_by.map((s) => RELATION_LABEL[s] ?? s).join(", ")})` : ""}.`);
      await load();
    } catch (e) {
      fail(e, "Could not choose it.");
    } finally {
      setBusy(null);
    }
  };

  const lastFrame = async (t: VideoTake) => {
    setBusy("last");
    try {
      const r = await api.post<FrameStarted>(`/takes/${t.id}/last-frame`, {});
      say(`The last frame becomes keyframe ${r.keyframe.n} of the next shot.`);
    } catch (e) {
      fail(e, "Could not take the last frame.");
    } finally {
      setBusy(null);
    }
  };

  const open = async (id?: string) => {
    const d = await load();
    if (id && d?.takes.some((t) => t.id === id)) setViewId(id);
  };

  if (shot === "missing")
    return (
      <div className="wide blank">
        <p>This shot does not exist, or you cannot see it.</p>
        <Link className="btn" href={`/p/${project.id}`}>
          Back to the project
        </Link>
      </div>
    );
  if (!shot || !data) return <div className="wide" aria-busy="true" />;
  const shotCode = shot.code;
  const refusals = animate?.refusals ?? [];
  const pairs = [...data.pairs].reverse(); // newest first

  return (
    <div className="wide" data-testid="takes-view">
      <p className="small muted" style={{ margin: "0 0 4px" }}>
        <Link href={`/p/${project.id}/shots`}>Shots</Link> / {shot.code}
      </p>
      <h2 className="sec">
        {shot.code} · {shot.action || "Untitled shot"}
      </h2>
      <ShotTabs projectId={project.id} shotId={shotId} />
      <p className="lede2">
        Each animation makes two takes from the chosen keyframe.{" "}
        {data.pair_type === "cut_inside" || data.pair_type === "selects"
          ? "This shot cuts inside: keep the better seconds of each take as selects."
          : "This shot keeps one take whole: keep A or B."}{" "}
        <span data-testid="take-count">
          {data.take_count} take{data.take_count === 1 ? "" : "s"}
        </span>
        {data.chosen_take_id && view?.id !== data.chosen_take_id ? " · one chosen" : ""}
      </p>

      <div className="shot-grid">
        <div>
          {canRun && (
            <section className="ws-panel" aria-label="Animate">
              <h3>Animate</h3>
              {refusals.length > 0 && (
                <ul className="refusals" data-testid="animate-refusals">
                  {refusals.map((r, i) => (
                    <li key={i}>
                      {String(r.detail ?? r.error ?? "")}
                      {r.error === "choose_a_keyframe" && (
                        <>
                          {" "}
                          <Link href={`/p/${project.id}/shots/${shotId}`}>Choose one</Link>
                        </>
                      )}
                    </li>
                  ))}
                </ul>
              )}
              <div className="row">
                <label className="row small">
                  Model
                  <select aria-label="Video tier" value={tier} onChange={(e) => setTier(e.target.value as "draft" | "final")}>
                    <option value="draft">Project&rsquo;s video draft model</option>
                    <option value="final">Project&rsquo;s video final model</option>
                  </select>
                </label>
                <Button variant="primary" onClick={() => void quotePair()} busy={busy === "animate"} disabled={!animate?.allowed}>
                  Animate a pair
                </Button>
                <span className="small muted">Two takes, one quote.</span>
              </div>
            </section>
          )}

          {pairs.map((p) => (
            <Fragment key={p.id}>
              <PairPlayer
                pair={p}
                shotCode={shotCode}
                canEdit={canEdit}
                canChoose={canChoose}
                onChanged={(id) => open(id)}
                onChoose={choose}
                onOpenTake={setViewId}
              />
              {p.takes.length === 2 && p.takes.every((t) => t.state === "ready") && (
                <div className="row" style={{ marginTop: -6, marginBottom: 12 }}>
                  <CompareInArena
                    label="Compare blind"
                    pool={{
                      title: `${shotCode}: takes ${p.takes.map((t) => t.n).join(" vs ")}`,
                      source: "take_pair",
                      source_ref: p.id,
                    }}
                  />
                </div>
              )}
            </Fragment>
          ))}

          {data.takes.length > 0 && (
            <section className="ws-panel" aria-label="Takes">
              <h3>Takes</h3>
              <div className="takes-strip" role="list" aria-label="Takes" data-testid="takes-strip">
                {data.takes.map((t) => (
                  <TakeThumb key={t.id} take={t} current={t.id === viewId} onClick={() => setViewId(t.id)} />
                ))}
              </div>
              {view && (
                <TakeDetail
                  take={view}
                  shotCode={shotCode}
                  onTime={setPlayhead}
                  actions={
                    <>
                      {canChoose && view.state === "ready" && !view.chosen && (
                        <Button variant="primary" onClick={() => void choose(view)} busy={busy === "choose"}>
                          Choose this take
                        </Button>
                      )}
                      {(canEdit || canRun) && view.state === "ready" && (
                        <Button onClick={() => setTool(tool === "salvage" ? null : "salvage")} aria-pressed={tool === "salvage"}>
                          Salvage…
                        </Button>
                      )}
                      {canRun && view.state === "ready" && (
                        <Button variant="quiet" onClick={() => setTool(tool === "region" ? null : "region")} aria-pressed={tool === "region"}>
                          Region edit…
                        </Button>
                      )}
                      {canEdit && view.chosen && (
                        <Button variant="quiet" onClick={() => void lastFrame(view)} busy={busy === "last"}>
                          Last frame → next shot
                        </Button>
                      )}
                    </>
                  }
                />
              )}
              {view && tool === "salvage" && (
                <SalvageDrawer
                  key={view.id}
                  take={view}
                  canEdit={canEdit}
                  canRun={canRun}
                  playhead={playhead}
                  onClose={() => setTool(null)}
                  onMade={(id) => {
                    setTool(null);
                    void open(id);
                  }}
                  onQuote={setQuote}
                />
              )}
              {view && tool === "region" && (
                <RegionEditTool
                  key={view.id}
                  projectId={project.id}
                  take={view}
                  canRun={canRun}
                  onClose={() => setTool(null)}
                  onQuote={setQuote}
                  onStarted={() => {
                    setTool(null);
                    void load();
                  }}
                />
              )}
            </section>
          )}
          {data.takes.length === 0 && !canRun && <p className="hint">No takes yet.</p>}
        </div>

        <aside className="margin" style={{ position: "static" }}>
          {team && (
            <section>
              <h4>Lineage</h4>
              {!lineage ? <p className="hint">The take in view shows here with everything that made it.</p> : <Lineage l={lineage} onOpen={setViewId} />}
            </section>
          )}
          {team && lineage && <TakeLearning shotId={shotId} kind="take" subjectId={lineage.id} traceId={lineage.trace_id} />}
          {data.chosen_take_id && (
            <section>
              <h4>Chosen take</h4>
              <p className="small" data-testid="chosen-take">
                {data.takes.find((t) => t.id === data.chosen_take_id)?.label ?? "—"}
                {team && data.saved_by.length > 0 && <> · saved by {data.saved_by.map((s) => RELATION_LABEL[s] ?? s).join(" ← ")}</>}
                {team && <> · {data.reroll_count} re-roll{data.reroll_count === 1 ? "" : "s"}</>}
              </p>
            </section>
          )}
        </aside>
      </div>

      <QuoteDialog
        quote={quote}
        onClose={() => setQuote(null)}
        onAccepted={async (r) => {
          setQuote(null);
          say(r.job_ids.length === 1 ? "Running." : `${r.job_ids.length} runs queued.`);
          const d = await load();
          const newest = d?.takes.filter((t) => t.quote_id === r.quote.id) ?? [];
          if (newest.length) setViewId(newest[0].id);
        }}
      />
    </div>
  );
}

function TakeThumb({ take, current, onClick }: { take: VideoTake; current: boolean; onClick: () => void }) {
  const url = useMediaUrl(take.state === "ready" ? take.media_id : null);
  return (
    <button
      role="listitem"
      className={take.chosen ? "chosen" : undefined}
      aria-current={current ? "true" : undefined}
      aria-label={`${take.label}${take.chosen ? " (chosen)" : ""}, ${take.state}`}
      data-relation={take.relation}
      data-state={take.state}
      onClick={onClick}
    >
      {url ? <video src={url} muted playsInline preload="metadata" /> : <span className="ph">{OPEN.has(take.state) ? "generating…" : take.state}</span>}
      <span className="cap">
        Take {take.n}
        {take.slot ?? ""} <Badge>{RELATION_LABEL[take.relation] ?? take.relation}</Badge>
        {take.chosen && <Badge tone="stamp">chosen</Badge>}
        {take.needs_look && <Badge tone="flag">needs a look</Badge>}
      </span>
    </button>
  );
}

function TakeDetail({ take, shotCode, actions, onTime }: { take: VideoTake; shotCode: string; actions: ReactNode; onTime: (t: number) => void }) {
  const url = useMediaUrl(take.state === "ready" ? take.media_id : null);
  const warnings = (take.warnings ?? []) as { message?: string }[];
  return (
    <div style={{ marginTop: 12 }} data-testid="take-detail">
      <div className="take-stage">
        {url ? (
          <video key={url} src={url} controls muted playsInline preload="auto" aria-label={`${shotCode} ${take.label}`} onTimeUpdate={(e) => onTime(e.currentTarget.currentTime)} />
        ) : (
          <span className="blankframe">{OPEN.has(take.state) ? "Generating…" : take.error ?? take.state}</span>
        )}
        <span className="edge-num">
          {shotCode} · {take.label.toUpperCase()}
          {take.model_id ? ` · ${take.model_id.toUpperCase()}` : ""}
        </span>
        <span className="tc">{secs(take.duration_s)}</span>
      </div>
      {warnings.map((w, i) => (
        <p key={i} className="quote-warn small">
          {w.message ?? String(w)}
        </p>
      ))}
      {take.state === "failed" && take.error && <p className="err">{take.error}</p>}
      <div className="row" style={{ marginTop: 10 }}>
        {actions}
      </div>
    </div>
  );
}

function Lineage({ l, onOpen }: { l: TakeLineage; onOpen: (id: string) => void }) {
  const parts = (l.prompt_parts ?? []) as unknown as PromptPart[];
  const ops = l.ops ?? {};
  return (
    <dl className="lineage" data-testid="take-lineage">
      <dt>Take</dt>
      <dd>
        {l.label} · {RELATION_LABEL[l.relation] ?? l.relation}
        {l.chosen && " · chosen"}
      </dd>
      {l.keyframe && (
        <>
          <dt>Started from</dt>
          <dd>
            {l.keyframe.tier === "final" ? "Final" : "Draft"} {l.keyframe.n} ({l.keyframe.relation})
          </dd>
        </>
      )}
      {l.parent_take_id && (
        <>
          <dt>Made from</dt>
          <dd>
            <button type="button" className="btn quiet small" onClick={() => onOpen(l.parent_take_id!)}>
              {l.earlier.find((t) => t.id === l.parent_take_id)?.label ?? "an earlier take"}
            </button>
          </dd>
        </>
      )}
      {Object.keys(ops).length > 0 && (
        <>
          <dt>Edit</dt>
          <dd className="small mono">{JSON.stringify(ops)}</dd>
        </>
      )}
      <dt>Motion prompt as typed</dt>
      <dd>{l.motion_prompt_typed || "—"}</dd>
      <dt>Motion prompt as sent</dt>
      <dd>{l.motion_prompt_sent || "—"}</dd>
      {parts.length > 0 && (
        <>
          <dt>Prompt parts</dt>
          <dd>
            <ul>
              {parts.map((p, i) => (
                <li key={i}>{SOURCE_LABEL[p.source_kind] ?? p.source_kind}</li>
              ))}
            </ul>
          </dd>
        </>
      )}
      {(l.chips ?? []).length > 0 && (
        <>
          <dt>Chips</dt>
          <dd>{(l.chips as Record<string, unknown>[]).map((c) => String(c.label ?? c.entry ?? "")).join(" · ")}</dd>
        </>
      )}
      {(l.references ?? []).length > 0 && (
        <>
          <dt>References</dt>
          <dd>
            <ul>
              {(l.references as Record<string, unknown>[]).map((r, i) => (
                <li key={i}>{String(r.role ?? "")}</li>
              ))}
            </ul>
          </dd>
        </>
      )}
      <dt>Model</dt>
      <dd>
        {l.model_id} · {l.provider_id}
        {l.seed !== null && l.seed !== undefined && <> · seed {l.seed}</>} · {secs(l.duration_s)}
      </dd>
      {Object.keys(l.settings ?? {}).length > 0 && (
        <>
          <dt>Settings</dt>
          <dd className="small mono">{JSON.stringify(l.settings)}</dd>
        </>
      )}
      {l.quote_id && (
        <>
          <dt>Quote</dt>
          <dd className="small mono">{l.quote_id.slice(0, 8)}</dd>
        </>
      )}
      {(l.earlier.length > 0 || l.later.length > 0) && (
        <>
          <dt>Versions</dt>
          <dd>
            {l.earlier.map((t) => (
              <button key={t.id} type="button" className="btn quiet small" onClick={() => onOpen(t.id)}>
                ← {t.label}
              </button>
            ))}
            {l.later.map((t) => (
              <button key={t.id} type="button" className="btn quiet small" onClick={() => onOpen(t.id)}>
                {t.label} →
              </button>
            ))}
          </dd>
        </>
      )}
    </dl>
  );
}
