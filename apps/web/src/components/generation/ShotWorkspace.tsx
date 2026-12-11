// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./generation.css";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useProject } from "@/components/board/ProjectShell";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { api, ApiError } from "@/lib/api/client";
import {
  refusal,
  SOURCE_LABEL,
  type CatalogModel,
  type ChipGroup,
  type Keyframe,
  type KeyframeLineage,
  type LintWarning,
  type Presets,
  type PromptPart,
  type PromptPreview,
  type Quote,
  type QuoteStarted,
  type Shot,
  type ShotRef,
  type ShotRefs,
} from "@/lib/api/generation";
import { useCan } from "@/lib/session/useCan";
import { MediaImg } from "./MediaImg";
import { ModelPicker } from "./ModelBits";
import { QuoteDialog } from "./QuoteDialog";
import { KeyframeReview } from "@/components/review/KeyframeReview";
import { BatchEditPanel } from "@/components/takes/BatchEditPanel";
import { ShotTabs } from "@/components/takes/ShotTabs";

const OPEN = new Set(["queued", "running"]);

/**
 * The shot workspace: keyframe viewer and version strip, chips, prompt parts with their sources and
 * lint, references with roles, "Get quote" and the lineage of the keyframe in view.
 */
export function ShotWorkspace({ shotId }: { shotId: string }) {
  const { project } = useProject();
  const say = useToast();
  const canRun = useCan("generation.run", project.id);
  const canEdit = useCan("content.edit", project.id);
  const [shot, setShot] = useState<Shot | null | "missing">(null);
  const [keyframes, setKeyframes] = useState<Keyframe[]>([]);
  const [viewId, setViewId] = useState<string | null>(null);
  const [lineage, setLineage] = useState<KeyframeLineage | null>(null);
  const [presets, setPresets] = useState<Presets | null>(null);
  const [chips, setChips] = useState<string[] | null>(null);
  const [prompt, setPrompt] = useState("");
  const [preview, setPreview] = useState<PromptPreview | null>(null);
  const [catalogue, setCatalogue] = useState<CatalogModel[]>([]);
  const [modelId, setModelId] = useState<string | null>(null);
  const [count, setCount] = useState(4);
  const [refs, setRefs] = useState<ShotRefs | null>(null);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [blocked, setBlocked] = useState<string | null>(null);
  const sid = encodeURIComponent(shotId);

  // ---- loading ---------------------------------------------------------------------------------
  const loadKeyframes = useCallback(async () => {
    const ks = await api.get<Keyframe[]>(`/shots/${sid}/keyframes`);
    setKeyframes(ks);
    return ks;
  }, [sid]);

  const loadRefs = useCallback(
    async (model?: string | null) => {
      const q = model ? `?model_id=${encodeURIComponent(model)}` : "";
      setRefs(await api.get<ShotRefs>(`/shots/${sid}/references${q}`));
    },
    [sid],
  );

  useEffect(() => {
    let alive = true; // a stale first load (dev double effects) must not reset a prompt being typed
    (async () => {
      try {
        const s = await api.get<Shot>(`/shots/${sid}`);
        if (!alive) return;
        setShot(s);
        setPrompt(s.keyframe_prompt ?? "");
        const [p, ks, cat] = await Promise.all([
          api.get<Presets>(`/presets?shot_id=${sid}`),
          loadKeyframes(),
          api.get<CatalogModel[]>("/models"),
          loadRefs(),
        ]);
        if (!alive) return;
        setPresets(p);
        setChips(p.preselected ?? []);
        setCatalogue(cat);
        // The strip shows (and takes clicks) as soon as the keyframes load, before presets, models and refs
        // do: keep a keyframe the user picked meanwhile, and only default to the chosen (or newest) one.
        const chosen = ks.find((k) => k.chosen) ?? ks[ks.length - 1];
        setViewId((cur) => (cur && ks.some((k) => k.id === cur) ? cur : (chosen?.id ?? null)));
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) setShot("missing");
        else if (alive) say(e instanceof Error ? e.message : "Could not load the shot.", { bad: true });
      }
    })();
    return () => {
      alive = false;
    };
  }, [sid, loadKeyframes, loadRefs, say]);

  // Prompt preview: refreshed when the typed prompt, chips or model change (debounced for typing).
  const typed = shot && shot !== "missing" && prompt.trim() !== (shot.keyframe_prompt ?? "").trim() ? prompt : null;
  useEffect(() => {
    if (!shot || shot === "missing" || chips === null) return;
    const t = setTimeout(async () => {
      const q = new URLSearchParams({ chips: chips.join(",") });
      if (typed) q.set("prompt", typed);
      if (modelId) q.set("model_id", modelId);
      try {
        const p = await api.get<PromptPreview>(`/shots/${sid}/keyframes/prompt?${q}`);
        setPreview(p);
        const g = p.gate_closed as { detail?: string } | null;
        setBlocked(g ? (g.detail ?? "The references gate has not passed yet.") : null);
      } catch {
        setPreview(null);
      }
    }, 300);
    return () => clearTimeout(t);
  }, [shot, sid, chips, typed, modelId]);

  // Lineage of the keyframe in view.
  useEffect(() => {
    if (!viewId) {
      setLineage(null);
      return;
    }
    let live = true;
    api.get<KeyframeLineage>(`/keyframes/${encodeURIComponent(viewId)}`).then(
      (l) => live && setLineage(l),
      () => live && setLineage(null),
    );
    return () => {
      live = false;
    };
  }, [viewId, keyframes]);

  // While anything is queued or running, follow it.
  const pending = keyframes.some((k) => OPEN.has(k.state));
  const polling = useRef(false);
  useEffect(() => {
    if (!pending || polling.current) return;
    polling.current = true;
    const t = setInterval(async () => {
      try {
        const ks = await loadKeyframes();
        if (!ks.some((k) => OPEN.has(k.state))) clearInterval(t);
      } catch {
        /* keep trying */
      }
    }, 1500);
    return () => {
      clearInterval(t);
      polling.current = false;
    };
  }, [pending, loadKeyframes]);

  // ---- actions -----------------------------------------------------------------------------------
  const started = async (r: QuoteStarted, what: string) => {
    if (r.started) {
      say(`${what} queued.`);
      const ks = await loadKeyframes();
      const newest = ks.filter((k) => k.quote_id === r.quote.id);
      if (newest.length) setViewId(newest[0].id);
    } else {
      setQuote(r.quote);
    }
  };

  const fail = (e: unknown, fallback: string) => {
    const r = e instanceof ApiError ? refusal(e.body) : {};
    const msg = r.message ?? (e instanceof Error ? e.message : fallback);
    if (r.error === "gate_closed") setBlocked(msg);
    say(msg, { bad: true });
  };

  const quoteDrafts = async () => {
    setBusy("drafts");
    try {
      const body: Record<string, unknown> = { count, chips: chips ?? [], via: "app" };
      if (typed) body.prompt = typed;
      if (modelId) body.model_id = modelId;
      await started(await api.post<QuoteStarted>(`/shots/${sid}/keyframes/quote`, body), count === 1 ? "Draft" : "Drafts");
    } catch (e) {
      fail(e, "Could not get a quote.");
    } finally {
      setBusy(null);
    }
  };

  const quoteFinal = async (k: Keyframe) => {
    setBusy("final");
    try {
      await started(await api.post<QuoteStarted>(`/keyframes/${k.id}/final/quote`, { via: "app" }), "Final");
    } catch (e) {
      fail(e, "Could not quote the final.");
    } finally {
      setBusy(null);
    }
  };

  const reroll = async (k: Keyframe) => {
    setBusy("reroll");
    try {
      await started(await api.post<QuoteStarted>(`/keyframes/${k.id}/reroll/quote`), "Re-roll");
    } catch (e) {
      fail(e, "Could not quote a re-roll.");
    } finally {
      setBusy(null);
    }
  };

  const choose = async (k: Keyframe) => {
    setBusy("choose");
    try {
      await api.post(`/shots/${sid}/keyframes/${k.id}/choose`);
      await loadKeyframes();
      say(k.tier === "final" ? "Final chosen for the storyboard." : "Draft chosen.");
    } catch (e) {
      fail(e, "Could not choose it.");
    } finally {
      setBusy(null);
    }
  };

  const toggleChip = (g: ChipGroup, key: string) =>
    setChips((cur) => {
      const s = new Set(cur ?? []);
      if (s.has(key)) s.delete(key);
      else {
        if (!g.multi) for (const c of g.chips) s.delete(c.key);
        s.add(key);
      }
      return [...s];
    });

  // ---- render ------------------------------------------------------------------------------------
  const view = keyframes.find((k) => k.id === viewId) ?? null;
  const byId = useMemo(() => new Map(keyframes.map((k) => [k.id, k])), [keyframes]);
  const label = (k: Keyframe) => `${k.tier === "final" ? "Final" : "Draft"} ${k.n}`;

  if (shot === "missing")
    return (
      <div className="wide blank">
        <p>This shot does not exist, or you cannot see it.</p>
        <Link className="btn" href={`/p/${project.id}`}>
          Back to the project
        </Link>
      </div>
    );
  if (!shot) return <div className="wide" aria-busy="true" />;

  const parts = (preview?.parts ?? []) as unknown as PromptPart[];
  const lint = (preview?.lint ?? []) as unknown as LintWarning[];

  return (
    <div className="wide" data-testid="shot-workspace">
      <p className="small muted" style={{ margin: "0 0 4px" }}>
        <Link href={`/p/${project.id}/shots`}>Shots</Link> / {shot.code}
      </p>
      <h2 className="sec">
        {shot.code} · {shot.action || "Untitled shot"}
      </h2>
      <ShotTabs projectId={project.id} shotId={shotId} />
      <p className="lede2">
        Find the frame with drafts, choose one, then render the final from it. Every keyframe keeps what made it.
      </p>
      {blocked && (
        <div className="banner" role="status" data-testid="gate-closed">
          {blocked} <Link href={`/p/${project.id}/board`}>Open the board</Link>
        </div>
      )}
      <div className="shot-grid">
        <div>
          <div className="kf-view" data-testid="keyframe-view">
            {view?.media_id ? (
              <MediaImg id={view.media_id} alt={`${shot.code} ${label(view)}`} />
            ) : (
              <span className="blankframe">
                {view ? (OPEN.has(view.state) ? "Rendering…" : view.error ?? view.state) : "No keyframe yet. Get a quote for drafts below."}
              </span>
            )}
            {view && (
              <span className="edge-num">
                {shot.code} · {label(view).toUpperCase()} · {view.model_id.toUpperCase()}
              </span>
            )}
          </div>
          {keyframes.length > 0 && (
            <div className="kf-strip" role="list" aria-label="Keyframes" data-testid="keyframe-strip">
              {keyframes.map((k) => (
                <button
                  key={k.id}
                  role="listitem"
                  className={k.chosen ? "chosen" : undefined}
                  aria-current={k.id === viewId ? "true" : undefined}
                  aria-label={`${label(k)}${k.chosen ? " (chosen)" : ""}, ${k.state}`}
                  data-tier={k.tier}
                  data-state={k.state}
                  onClick={() => setViewId(k.id)}
                >
                  {k.media_id ? <MediaImg id={k.media_id} alt="" /> : <span className="ph">{k.state}</span>}
                  <span className="cap">
                    <Badge tone={k.tier === "final" ? "stamp" : "neutral"}>{k.tier}</Badge> {k.n}
                    {k.chosen && <Badge tone="stamp">chosen</Badge>}
                    {k.needs_look && <Badge tone="flag">needs a look</Badge>}
                  </span>
                </button>
              ))}
            </div>
          )}
          {view && (
            <div className="row" style={{ marginTop: 10 }}>
              {canEdit && view.state === "ready" && !view.chosen && (
                <Button onClick={() => void choose(view)} busy={busy === "choose"}>
                  {view.tier === "final" ? "Use for the storyboard" : "Choose this draft"}
                </Button>
              )}
              {canRun && view.tier === "draft" && view.chosen && (
                <Button variant="primary" onClick={() => void quoteFinal(view)} busy={busy === "final"}>
                  Render final
                </Button>
              )}
              {canRun && view.state !== "queued" && view.state !== "running" && (
                <Button variant="quiet" onClick={() => void reroll(view)} busy={busy === "reroll"}>
                  Re-roll
                </Button>
              )}
              {view.state === "failed" && view.error && <span className="err">{view.error}</span>}
            </div>
          )}

          <BatchEditPanel projectId={project.id} keyframes={keyframes} viewId={viewId} canRun={canRun} onChanged={loadKeyframes} />

          <section className="ws-panel" aria-label="Chips">
            <h3>Chips</h3>
            {presets?.empty_message && <p className="hint">{presets.empty_message}</p>}
            {(presets?.groups ?? []).map((g) => (
              <div className="chipgroup" key={g.group} role="group" aria-label={g.label}>
                <span>{g.label}</span>
                {g.chips.map((c) => (
                  <button
                    key={c.key}
                    type="button"
                    className="chip"
                    aria-pressed={chips?.includes(c.key) ?? false}
                    title={`${c.phrase}\n${c.why}\n${c.pack_id} ${c.pack_version}`}
                    onClick={() => toggleChip(g, c.key)}
                  >
                    {c.label}
                  </button>
                ))}
              </div>
            ))}
          </section>

          <section className="ws-panel" aria-label="Prompt">
            <h3>Prompt</h3>
            <textarea
              className="note"
              aria-label="Keyframe prompt"
              rows={3}
              style={{ width: "100%" }}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
            />
            {typed && (
              <p className="hint small">
                Typed for this run; the shot&rsquo;s own prompt stays as it is.{" "}
                <button type="button" className="btn quiet small" onClick={() => setPrompt(shot.keyframe_prompt ?? "")}>
                  Use the shot&rsquo;s prompt
                </button>
              </p>
            )}
            <ol className="parts" aria-label="Prompt parts" data-testid="prompt-parts">
              {parts.map((p, i) => (
                <li key={i} className={p.source_kind === "lock" ? "lock" : p.source_kind === "chip" ? "chip-part" : undefined}>
                  {p.text}
                  <small>{SOURCE_LABEL[p.source_kind] ?? p.source_kind}{partNote(p)}</small>
                </li>
              ))}
            </ol>
            {lint.length > 0 && (
              <ul className="lint" aria-label="Prompt warnings" data-testid="prompt-lint">
                {lint.map((w, i) => (
                  <li key={i}>{w.message}</li>
                ))}
              </ul>
            )}
          </section>

          <section className="ws-panel" aria-label="References">
            <h3>References</h3>
            <RefList refs={refs} canEdit={canEdit} onChanged={() => void loadRefs(modelId)} shotId={sid} />
          </section>

          <section className="ws-panel" aria-label="Generate">
            <h3>Drafts</h3>
            <div className="row">
              <label className="row small">
                Model
                <ModelPicker
                  label="Draft model"
                  step="keyframe_draft"
                  value={modelId}
                  catalogue={catalogue}
                  emptyLabel={preview?.model_id ? `Project's: ${preview.model_id}` : "Project's draft model"}
                  onChange={(m) => {
                    setModelId(m);
                    void loadRefs(m);
                  }}
                />
              </label>
              <label className="row small">
                How many
                <select aria-label="How many drafts" value={count} onChange={(e) => setCount(Number(e.target.value))}>
                  {[1, 2, 3, 4, 6, 8].map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
                </select>
              </label>
              {canRun && (
                <Button variant="primary" onClick={() => void quoteDrafts()} busy={busy === "drafts"} disabled={!!blocked}>
                  Get quote
                </Button>
              )}
            </div>
          </section>
        </div>

        <aside className="margin" style={{ position: "static" }}>
          {view && view.state === "ready" && (
            <section aria-label="Review">
              <h4>Review</h4>
              <KeyframeReview key={view.id} projectId={project.id} keyframeId={view.id} />
            </section>
          )}
          <section>
            <h4>Lineage</h4>
            {!lineage ? (
              <p className="hint">The keyframe in view shows here with everything that made it.</p>
            ) : (
              <Lineage l={lineage} byId={byId} onOpen={setViewId} />
            )}
          </section>
        </aside>
      </div>
      <QuoteDialog
        quote={quote}
        onClose={() => setQuote(null)}
        onAccepted={async (r) => {
          setQuote(null);
          say(r.job_ids.length === 1 ? "Running." : `${r.job_ids.length} runs queued.`);
          const ks = await loadKeyframes();
          const newest = ks.filter((k) => k.quote_id === r.quote.id);
          if (newest.length) setViewId(newest[0].id);
        }}
      />
    </div>
  );
}

function partNote(p: PromptPart): string {
  const r = (p.source_ref ?? {}) as Record<string, unknown>;
  if (p.source_kind === "lock" && r.character) return ` · ${String(r.character)}${r.version ? ` v${String(r.version)}` : ""}`;
  if (p.source_kind === "chip" && r.pack) return ` · ${String(r.pack)} ${String(r.pack_version ?? "")}`;
  if (p.source_kind === "house_rule" && r.rule) return ` · ${String(r.rule)}`;
  if (Array.isArray(r.outfit_removed) && r.outfit_removed.length) return " · outfit text cut (a wardrobe picture is attached)";
  return "";
}

function RefList({ refs, canEdit, onChanged, shotId }: { refs: ShotRefs | null; canEdit: boolean; onChanged: () => void; shotId: string }) {
  const say = useToast();
  if (!refs) return <p className="muted small">Loading…</p>;
  const limit = refs.limit as { max_refs?: number; over?: number; message?: string } | null;
  const setRole = async (r: ShotRef, role: string) => {
    try {
      await api.patch(`/shot-references/${r.id}`, { role });
      onChanged();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not change the role.", { bad: true });
    }
  };
  const remove = async (r: ShotRef) => {
    try {
      await api.del(`/shot-references/${r.id}`);
      onChanged();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not remove it.", { bad: true });
    }
  };
  const reseed = async () => {
    try {
      await api.post(`/shots/${shotId}/references/seed`);
      onChanged();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not re-seed.", { bad: true });
    }
  };
  return (
    <>
      {refs.references.length === 0 ? (
        <p className="hint">No references yet: lock plates and kept pictures of the shot&rsquo;s characters, places and props appear here.</p>
      ) : (
        <ul className="refs" data-testid="shot-refs">
          {refs.references.map((r) => (
            <li key={r.id}>
              <MediaImg id={r.media_id} alt={`${r.role} reference`} />
              <div>
                <select aria-label="Role" value={r.role} disabled={!canEdit} onChange={(e) => void setRole(r, e.target.value)}>
                  {refs.roles.map((x) => (
                    <option key={x} value={x}>
                      {x.replace("_", " ")}
                    </option>
                  ))}
                </select>{" "}
                <span className="small muted">{r.source_kind.replace("_", " ")}</span>
                {!r.sent && <Badge tone="flag">not sent</Badge>}
                {r.flag && <div className="flags">{r.flag}</div>}
                {r.duplicates.length > 0 && !r.flag && <div className="flags">Teaches the same thing as another reference.</div>}
              </div>
              {canEdit && (
                <Button size="small" variant="quiet" onClick={() => void remove(r)} aria-label="Remove reference">
                  Remove
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {limit?.message && <p className="quote-warn small">{limit.message}</p>}
      {canEdit && (
        <Button size="small" variant="quiet" onClick={() => void reseed()}>
          Re-seed from the shot
        </Button>
      )}
    </>
  );
}

function Lineage({ l, byId, onOpen }: { l: KeyframeLineage; byId: Map<string, Keyframe>; onOpen: (id: string) => void }) {
  const parts = (l.prompt_parts ?? []) as unknown as PromptPart[];
  const parent = l.parent_id ? byId.get(l.parent_id) : undefined;
  const name = (k: { tier: string; n: number }) => `${k.tier === "final" ? "Final" : "Draft"} ${k.n}`;
  const settings = l.settings ?? {};
  // learning-loop 8.1 (ll2 b9c408f): the library prompt and version that made it; null when none did
  const lib = l as KeyframeLineage & { prompt_key?: string | null; prompt_version_label?: string | null };
  return (
    <dl className="lineage" data-testid="lineage">
      <dt>Keyframe</dt>
      <dd>
        {name(l)} · {l.relation}
        {l.chosen && " · chosen"}
      </dd>
      {l.parent_id && (
        <>
          <dt>Made from</dt>
          <dd data-testid="lineage-parent">
            <button type="button" className="btn quiet small" onClick={() => onOpen(l.parent_id!)}>
              {parent ? name(parent) : "an earlier keyframe"}
            </button>
          </dd>
        </>
      )}
      {lib.prompt_key && (
        <>
          <dt>Library prompt</dt>
          <dd data-testid="lineage-prompt">
            <Link href={`/prompts/${encodeURIComponent(lib.prompt_key)}${l.prompt_version_id ? `?v=${encodeURIComponent(l.prompt_version_id)}` : ""}`}>
              {lib.prompt_key} v{lib.prompt_version_label}
            </Link>
          </dd>
        </>
      )}
      <dt>Prompt as typed</dt>
      <dd>{l.prompt_typed || "—"}</dd>
      <dt>Prompt as sent</dt>
      <dd>{l.prompt_sent}</dd>
      {parts.length > 0 && (
        <>
          <dt>Prompt parts</dt>
          <dd>
            <ul>
              {parts.map((p, i) => (
                <li key={i}>
                  {SOURCE_LABEL[p.source_kind] ?? p.source_kind}
                  {partNote(p)}
                </li>
              ))}
            </ul>
          </dd>
        </>
      )}
      {(l.chips ?? []).length > 0 && (
        <>
          <dt>Chips</dt>
          <dd>
            {(l.chips as Record<string, unknown>[])
              .map((c) => `${String(c.label ?? c.entry ?? "")} (${String(c.pack ?? "")} ${String(c.pack_version ?? "")})`)
              .join(" · ")}
          </dd>
        </>
      )}
      {(l.references ?? []).length > 0 && (
        <>
          <dt>References</dt>
          <dd>
            <ul>
              {(l.references as Record<string, unknown>[]).map((r, i) => (
                <li key={i}>
                  {String(r.role ?? "")} · <span className="mono small">{String(r.sha256 ?? "").slice(0, 10) || "no checksum"}</span>
                </li>
              ))}
            </ul>
          </dd>
        </>
      )}
      {Object.keys(l.lock_versions ?? {}).length > 0 && (
        <>
          <dt>Lock versions</dt>
          <dd className="small mono">{JSON.stringify(l.lock_versions)}</dd>
        </>
      )}
      <dt>Model</dt>
      <dd>
        {l.model_id} · {l.provider_id}
        {l.seed !== null && l.seed !== undefined && <> · seed {l.seed}</>}
      </dd>
      {Object.keys(settings).length > 0 && (
        <>
          <dt>Settings</dt>
          <dd className="small mono">{JSON.stringify(settings)}</dd>
        </>
      )}
      {l.licence_ack && (
        <>
          <dt>Licence warnings acknowledged</dt>
          <dd className="small">{JSON.stringify(l.licence_ack)}</dd>
        </>
      )}
      {l.needs_look && (
        <>
          <dt>Needs a look</dt>
          <dd>{(l.needs_look_reasons ?? []).map((r) => String((r as { message?: unknown }).message ?? JSON.stringify(r))).join("; ")}</dd>
        </>
      )}
      {(l.earlier.length > 0 || l.later.length > 0) && (
        <>
          <dt>Versions</dt>
          <dd>
            {l.earlier.map((k) => (
              <button key={k.id} type="button" className="btn quiet small" onClick={() => onOpen(k.id)}>
                ← {name(k)}
              </button>
            ))}
            {l.later.map((k) => (
              <button key={k.id} type="button" className="btn quiet small" onClick={() => onOpen(k.id)}>
                {name(k)} →
              </button>
            ))}
          </dd>
        </>
      )}
    </dl>
  );
}
