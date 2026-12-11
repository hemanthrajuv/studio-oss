// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "@/components/generation/generation.css";
import "./takes.css";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { useProject } from "@/components/board/ProjectShell";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { useToast } from "@/components/Toast";
import { MediaImg } from "@/components/generation/MediaImg";
import { api, ApiError } from "@/lib/api/client";
import { money, refusal, type Shot } from "@/lib/api/generation";
import { useCan } from "@/lib/session/useCan";
import { useMediaUrl, useTeam, type BlockingRun } from "./api";
import { ShotTabs } from "./ShotTabs";

const BUSY = new Set(["drafting", "rendering"]);
const STATE_LABEL: Record<string, string> = {
  drafting: "Writing the script…",
  scripted: "Script ready, not rendered",
  refused: "Refused before running",
  rendering: "Rendering in the sandbox…",
  rendered: "Rendered",
  failed: "Failed",
};

interface Estimate {
  cost_usd: number | string;
  included?: boolean;
}

/**
 * Shot workspace → Blocking: a language model writes a Blender script from the shot plan; the server
 * runs it in a sandbox and the render becomes a composition reference of the shot. Every script version
 * and render is kept; a version can be edited by hand or revised with a note.
 */
export function BlockingPanel({ shotId }: { shotId: string }) {
  const { project } = useProject();
  const say = useToast();
  const canRun = useCan("generation.run", project.id);
  const team = useTeam(project.id);
  const sid = encodeURIComponent(shotId);
  const [shot, setShot] = useState<Shot | null | "missing">(null);
  const [runs, setRuns] = useState<BlockingRun[] | null>(null);
  const [viewId, setViewId] = useState<string | null>(null);
  const [script, setScript] = useState("");
  const [scriptOf, setScriptOf] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<{ estimate: Estimate; body: Record<string, unknown> } | null>(null);

  const seq = useRef(0);
  const load = useCallback(async () => {
    const n = ++seq.current;
    const rs = await api.get<BlockingRun[]>(`/shots/${sid}/blocking`);
    if (n !== seq.current) return null;
    setRuns(rs);
    return rs;
  }, [sid]);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const s = await api.get<Shot>(`/shots/${sid}`);
        if (!alive) return;
        setShot(s);
        const rs = await load();
        if (alive && rs) setViewId((cur) => cur ?? rs[0]?.id ?? null);
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) setShot("missing");
        else if (alive) say(e instanceof Error ? e.message : "Could not load blocking.", { bad: true });
      }
    })();
    return () => {
      alive = false;
    };
  }, [sid, load, say]);

  const pending = !!runs?.some((r) => BUSY.has(r.state));
  useEffect(() => {
    if (!pending) return;
    const t = setInterval(() => void load().catch(() => undefined), 1500);
    return () => clearInterval(t);
  }, [pending, load]);

  const view = runs?.find((r) => r.id === viewId) ?? null;
  // The editor holds the version in view; it follows that version until the person types.
  useEffect(() => {
    if (!view) return;
    if (scriptOf !== view.id || (script === "" && view.script)) {
      setScript(view.script);
      setScriptOf(view.id);
    }
  }, [view, scriptOf, script]);
  const edited = !!view && scriptOf === view.id && script !== view.script;

  const fail = (e: unknown, fallback: string) => {
    const r = e instanceof ApiError ? refusal(e.body) : {};
    say(r.message ?? (e instanceof Error ? e.message : fallback), { bad: true });
  };

  /** Ask for a draft or a revision. A paid writing model answers 422 with its estimate first: ask, then send the ceiling. */
  const request = async (body: Record<string, unknown>) => {
    setBusy(body.parent_run_id ? "revise" : "draft");
    try {
      const r = await api.post<BlockingRun>(`/shots/${sid}/blocking`, body);
      setConfirm(null);
      setNote("");
      say(`Writing blocking v${r.n}.`);
      await load();
      setViewId(r.id);
    } catch (e) {
      const r = e instanceof ApiError ? refusal(e.body) : {};
      if (r.error === "cost_ceiling_required" && r.estimate) {
        setConfirm({ estimate: r.estimate as Estimate, body });
      } else fail(e, "Could not ask for blocking.");
    } finally {
      setBusy(null);
    }
  };

  const saveScript = async () => {
    if (!view) return;
    setBusy("save");
    try {
      const r = await api.put<BlockingRun>(`/blocking-runs/${view.id}/script`, { script, note: note.trim() || null });
      setNote("");
      say(r.state === "refused" ? `Saved as v${r.n}, but it was refused: ${r.error ?? ""}` : `Saved as v${r.n}.`, { bad: r.state === "refused" });
      await load();
      setViewId(r.id);
    } catch (e) {
      fail(e, "Could not save the script.");
    } finally {
      setBusy(null);
    }
  };

  const render = async () => {
    if (!view) return;
    setBusy("run");
    try {
      await api.post<BlockingRun>(`/blocking-runs/${view.id}/run`);
      say(`Rendering v${view.n} in the sandbox.`);
      await load();
    } catch (e) {
      fail(e, "Could not render it.");
      await load().catch(() => undefined);
    } finally {
      setBusy(null);
    }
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
  if (!shot || !runs) return <div className="wide" aria-busy="true" />;

  const problems = (view?.problems ?? []) as { message?: string; line?: number }[];

  return (
    <div className="wide" data-testid="blocking-panel">
      <p className="small muted" style={{ margin: "0 0 4px" }}>
        <Link href={`/p/${project.id}/shots`}>Shots</Link> / {shot.code}
      </p>
      <h2 className="sec">
        {shot.code} · {shot.action || "Untitled shot"}
      </h2>
      <ShotTabs projectId={project.id} shotId={shotId} />
      <p className="lede2">
        See the staging before generating: a script is written from the shot plan ({shot.size ?? "size"}, {shot.lens_mm ? `${shot.lens_mm} mm` : "lens"},{" "}
        {shot.seconds} s) and rendered in a locked-down sandbox. The render is attached to the shot&rsquo;s references.
      </p>

      <div className="shot-grid">
        <div>
          {!view ? (
            <section className="ws-panel">
              <h3>No blocking yet</h3>
              {canRun ? (
                <Button variant="primary" onClick={() => void request({})} busy={busy === "draft"}>
                  Draft blocking
                </Button>
              ) : (
                <p className="hint">Nobody has drafted blocking for this shot yet.</p>
              )}
            </section>
          ) : (
            <>
              <section className="ws-panel" aria-label="Render">
                <h3>
                  Blocking v{view.n} · <span data-testid="blocking-state">{STATE_LABEL[view.state] ?? view.state}</span>
                </h3>
                <BlockingRender run={view} code={shot.code} />
                {view.reference_id && (
                  <p className="small" data-testid="blocking-attached">
                    Attached to {shot.code}&rsquo;s references as composition.{" "}
                    <Link href={`/p/${project.id}/shots/${shotId}`}>See references</Link>
                  </p>
                )}
                {view.error && <p className="err">{view.error}</p>}
                {problems.length > 0 && (
                  <ul className="refusals" aria-label="Script problems">
                    {problems.map((p, i) => (
                      <li key={i}>
                        {p.line ? `Line ${p.line}: ` : ""}
                        {p.message ?? JSON.stringify(p)}
                      </li>
                    ))}
                  </ul>
                )}
                {canRun && view.state === "scripted" && (
                  <Button variant="primary" onClick={() => void render()} busy={busy === "run"} disabled={edited}>
                    Render v{view.n}
                  </Button>
                )}
                {edited && <span className="small muted"> Save the edit as a new version to render it.</span>}
              </section>

              {team && (
                <section className="ws-panel" aria-label="Script">
                  <h3>Script v{view.n}{view.origin === "you" ? " · edited by hand" : ""}</h3>
                  {view.notes && <p className="small">{view.notes}</p>}
                  <textarea
                    className="script-box"
                    aria-label="Blocking script"
                    spellCheck={false}
                    value={script}
                    readOnly={!canRun || BUSY.has(view.state)}
                    onChange={(e) => setScript(e.target.value)}
                  />
                  {canRun && (
                    <>
                      <label className="field" style={{ marginTop: 10, display: "block" }}>
                        <span className="small">Note (what to change)</span>
                        <textarea className="note" aria-label="Revision note" rows={2} style={{ width: "100%" }} value={note} onChange={(e) => setNote(e.target.value)} placeholder="camera lower, at hip height" />
                      </label>
                      <div className="row" style={{ marginTop: 8 }}>
                        <Button onClick={() => void saveScript()} busy={busy === "save"} disabled={!edited}>
                          Save edit as v{Math.max(...runs.map((r) => r.n)) + 1}
                        </Button>
                        <Button onClick={() => void request({ parent_run_id: view.id, note: note.trim() })} busy={busy === "revise"} disabled={!note.trim() || BUSY.has(view.state)}>
                          Revise with the note
                        </Button>
                      </div>
                    </>
                  )}
                </section>
              )}
            </>
          )}
        </div>

        <aside className="margin" style={{ position: "static" }}>
          <section>
            <h4>Versions</h4>
            {runs.length === 0 ? (
              <p className="hint">Every script version and render is kept here.</p>
            ) : (
              <ul className="runs" data-testid="blocking-runs">
                {runs.map((r) => (
                  <li key={r.id}>
                    <button type="button" aria-current={r.id === viewId ? "true" : undefined} onClick={() => setViewId(r.id)}>
                      v{r.n} <Badge tone={r.state === "rendered" ? "stamp" : r.state === "failed" || r.state === "refused" ? "bad" : "neutral"}>{r.state}</Badge>
                      {r.note && <span className="small muted"> · {r.note}</span>}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {canRun && runs.length > 0 && (
              <Button size="small" variant="quiet" onClick={() => void request({})} busy={busy === "draft"}>
                Draft afresh
              </Button>
            )}
          </section>
        </aside>
      </div>

      <Dialog open={!!confirm} onClose={() => setConfirm(null)} title="Write the blocking script?">
        {confirm && (
          <>
            <p>
              The writing model is expected to cost about <b>{money(confirm.estimate.cost_usd)}</b> for this script.
            </p>
            <div className="row">
              <Button
                variant="primary"
                busy={busy === "draft" || busy === "revise"}
                onClick={() => void request({ ...confirm.body, max_cost_usd: Number(confirm.estimate.cost_usd) })}
              >
                Yes, write it
              </Button>
              <Button variant="quiet" onClick={() => setConfirm(null)}>
                Cancel
              </Button>
            </div>
          </>
        )}
      </Dialog>
    </div>
  );
}

function BlockingRender({ run, code }: { run: BlockingRun; code: string }) {
  const ids = run.output_media_ids ?? [];
  // the animatic (when the shot moves) comes first, then the still
  const [first] = ids;
  const url = useMediaUrl(run.render_kind === "animatic" ? first : null);
  if (!ids.length)
    return (
      <div className="blocking-render">
        <span className="blankframe" style={{ display: "flex", aspectRatio: "16 / 9", alignItems: "center", justifyContent: "center", color: "#bbb" }}>
          {BUSY.has(run.state) ? STATE_LABEL[run.state] : "No render yet"}
        </span>
      </div>
    );
  return (
    <div className="blocking-render" data-testid="blocking-render">
      {run.render_kind === "animatic" && url ? (
        <video src={url} controls muted playsInline aria-label={`${code} blocking animatic v${run.n}`} />
      ) : (
        <MediaImg id={ids[ids.length - 1]} alt={`${code} blocking v${run.n}`} />
      )}
    </div>
  );
}
