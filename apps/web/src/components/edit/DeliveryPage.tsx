// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Delivery tab (edit-and-delivery 7.7, screen 08-delivery): pick a version of the cut and the platform presets
// (reframe for non-16:9 ones), render, then the outputs with their measured loudness and downloads, the
// checklist (automatic results and manual ticks), captions, OTIO export, and "Mark delivered" (a reason when
// items are open). Actions need `delivery.manage`; the team-only client review button shows only in team
// workspaces. Guests get no delivery routes: delivered work reaches them through client review.

import "./edit.css";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Badge, type BadgeTone } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Dialog } from "@/components/Dialog";
import { JobProgress } from "@/components/JobProgress";
import { useToast } from "@/components/Toast";
import { useProject } from "@/components/board/ProjectShell";
import { api, ApiError } from "@/lib/api/client";
import {
  LOUDNESS,
  timecode,
  type Caption,
  type CaptionsOut,
  type CheckItem,
  type DeliveryOut,
  type DeliveryOutput,
  type PresetOut,
  type TimelineOut,
  type TimelineVersion,
} from "@/lib/api/edit";
import { pid } from "@/lib/projects";
import { useCan } from "@/lib/session/useCan";

interface Reframe {
  mode: "crop" | "pad";
  x_center: number;
}

const STATE_TONE: Record<string, BadgeTone> = { pass: "stamp", ticked: "stamp", done: "stamp", ready: "stamp", fail: "bad", failed: "bad", open: "flag", rendering: "neutral", queued: "neutral", running: "neutral" };
const num = (v: unknown) => (typeof v === "number" ? v : null);
const wide = (p: PresetOut) => {
  const w = num(p.settings.width);
  const h = num(p.settings.height);
  return !w || !h || Math.abs(w / h - 16 / 9) < 0.01;
};

export function DeliveryPage() {
  const projectId = useProject().project.id;
  const say = useToast();
  const canManage = useCan("delivery.manage", projectId);
  const [t, setT] = useState<TimelineOut | null>(null);
  const [versions, setVersions] = useState<TimelineVersion[]>([]);
  const [presets, setPresets] = useState<PresetOut[]>([]);
  const [deliveries, setDeliveries] = useState<DeliveryOut[] | null>(null);
  const [hidden, setHidden] = useState(false);
  const [version, setVersion] = useState<number | null>(null);
  const [picked, setPicked] = useState<Record<string, Reframe | null>>({});
  const [busy, setBusy] = useState(false);
  const [current, setCurrent] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const ds = await api.get<DeliveryOut[]>(`/projects/${pid(projectId)}/deliveries`);
      setDeliveries(ds);
      setCurrent((c) => c ?? ds[0]?.id ?? null);
    } catch (e) {
      if (e instanceof ApiError && (e.status === 404 || e.status === 403)) setHidden(true);
      else say(e instanceof Error ? e.message : "Could not load deliveries.", { bad: true });
      return;
    }
    try {
      const tl = await api.get<TimelineOut>(`/projects/${pid(projectId)}/timeline`);
      setT(tl);
      setVersion((v) => v ?? (tl.version || null));
      if (tl.version) setVersions(await api.get<TimelineVersion[]>(`/timelines/${tl.id}/versions`));
      setPresets(await api.get<PresetOut[]>("/delivery-presets"));
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load the cut.", { bad: true });
    }
  }, [projectId, say]);

  useEffect(() => {
    void load();
  }, [load]);

  const delivery = deliveries?.find((d) => d.id === current) ?? null;

  // Poll the open delivery while its outputs render.
  useEffect(() => {
    if (!delivery || delivery.state !== "rendering") return;
    const id = setInterval(async () => {
      try {
        const d = await api.get<DeliveryOut>(`/deliveries/${delivery.id}`);
        setDeliveries((ds) => (ds ?? []).map((x) => (x.id === d.id ? d : x)));
      } catch {
        /* keep polling */
      }
    }, 1500);
    return () => clearInterval(id);
  }, [delivery]);

  const update = (d: DeliveryOut) => setDeliveries((ds) => (ds ?? []).map((x) => (x.id === d.id ? d : x)));

  const start = async () => {
    const outputs = Object.entries(picked).map(([preset_key, r]) => ({ preset_key, reframe: r }));
    if (!outputs.length) return say("Pick at least one preset.", { bad: true });
    setBusy(true);
    try {
      const d = await api.post<DeliveryOut>(`/projects/${pid(projectId)}/deliveries`, { version, outputs });
      setDeliveries((ds) => [d, ...(ds ?? [])]);
      setCurrent(d.id);
      setPicked({});
      say(`Rendering ${outputs.length} output${outputs.length === 1 ? "" : "s"} from version ${d.version}.`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not start the delivery.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  if (hidden)
    return (
      <div className="wide ed">
        <h2 className="sec">Delivery</h2>
        <p className="lede2" data-testid="delivery-hidden">
          Delivery is for the production team. Finished work reaches you through client review.
        </p>
      </div>
    );
  if (!deliveries) return <div className="wide" aria-busy="true" />;

  return (
    <div className="wide ed">
      <h2 className="sec">Delivery</h2>
      <p className="lede2">Render masters for each platform from a version of the cut, check loudness, licences and captions, and mark it delivered.</p>
      <div className="two">
        <div>
          {delivery ? (
            <DeliveryView key={delivery.id} d={delivery} canManage={canManage} projectBase={`/p/${pid(projectId)}`} onChange={update} />
          ) : (
            <Card>
              <p className="muted">No delivery yet. {canManage ? "Pick presets on the right and render." : "The editor or producer starts one from here."}</p>
            </Card>
          )}
        </div>
        <aside>
          {canManage && t && (
            <Card title="New delivery" data-testid="new-delivery">
              {!t.version ? (
                <p className="muted">
                  There is no cut yet. <Link href={`/p/${pid(projectId)}/edit`}>Assemble it on Edit</Link> first.
                </p>
              ) : (
                <>
                  <label className="field">
                    <span className="label">Version of the cut</span>
                    <select value={version ?? ""} onChange={(e) => setVersion(Number(e.target.value))}>
                      {[...versions]
                        .sort((a, b) => b.version - a.version)
                        .map((v) => (
                          <option key={v.version} value={v.version}>
                            v{v.version}
                            {v.version === t.version ? " (latest)" : ""} · {v.note || v.via}
                          </option>
                        ))}
                    </select>
                  </label>
                  <ul className="presets" aria-label="Presets">
                    {presets.map((p) => {
                      const on = p.key in picked;
                      const r = picked[p.key];
                      return (
                        <li key={p.key} data-preset={p.key}>
                          <label className="row">
                            <input
                              type="checkbox"
                              checked={on}
                              onChange={(e) =>
                                setPicked((x) => {
                                  const n = { ...x };
                                  if (e.target.checked) n[p.key] = wide(p) ? null : { mode: p.settings.aspect === "pad" ? "pad" : "crop", x_center: 0.5 };
                                  else delete n[p.key];
                                  return n;
                                })
                              }
                            />
                            {p.name}
                            <span className="muted small">
                              {num(p.settings.width) ? `${p.settings.width}×${p.settings.height}` : "source size"}
                              {typeof p.settings.lufs === "number" ? ` · ${p.settings.lufs} LUFS` : ""}
                            </span>
                          </label>
                          {on && r && (
                            <div className="reframe">
                              <select aria-label={`Reframe ${p.name}`} value={r.mode} onChange={(e) => setPicked((x) => ({ ...x, [p.key]: { ...r, mode: e.target.value as Reframe["mode"] } }))}>
                                <option value="crop">Crop</option>
                                <option value="pad">Pad (bars)</option>
                              </select>
                              {r.mode === "crop" && (
                                <label className="row small">
                                  Centre
                                  <input
                                    type="range"
                                    min={0}
                                    max={1}
                                    step={0.05}
                                    value={r.x_center}
                                    aria-label={`Crop centre for ${p.name}`}
                                    onChange={(e) => setPicked((x) => ({ ...x, [p.key]: { ...r, x_center: Number(e.target.value) } }))}
                                  />
                                  {Math.round(r.x_center * 100)}%
                                </label>
                              )}
                            </div>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                  <Button variant="primary" onClick={start} busy={busy} disabled={!Object.keys(picked).length}>
                    Render
                  </Button>
                </>
              )}
            </Card>
          )}
          {deliveries.length > 1 && (
            <Card title="Earlier deliveries" style={{ marginTop: 18 }}>
              <ul className="checks">
                {deliveries.map((d) => (
                  <li key={d.id}>
                    <button className="btn quiet small" aria-current={d.id === current ? "true" : undefined} onClick={() => setCurrent(d.id)}>
                      v{d.version} · {new Date(d.created_at).toLocaleString()}
                    </button>
                    <Badge tone={STATE_TONE[d.state] ?? "neutral"}>{d.state}</Badge>
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </aside>
      </div>
    </div>
  );
}

// -------------------------------------------------------------------------------------------- one delivery

function DeliveryView({ d, canManage, projectBase, onChange }: { d: DeliveryOut; canManage: boolean; projectBase: string; onChange: (d: DeliveryOut) => void }) {
  const say = useToast();
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const done = d.state === "done";

  const tick = async (c: CheckItem, ticked: boolean) => {
    onChange({ ...d, checklist: d.checklist.map((x) => (x.key === c.key ? { ...x, state: ticked ? "ticked" : "open" } : x)) }); // shown at once
    try {
      onChange(await api.post<DeliveryOut>(`/deliveries/${d.id}/checks/${c.key}`, { ticked }));
    } catch (e) {
      onChange(d);
      say(e instanceof Error ? e.message : "Could not save the tick.", { bad: true });
    }
  };

  const markDone = async (override?: string) => {
    setBusy(true);
    try {
      onChange(await api.post<DeliveryOut>(`/deliveries/${d.id}/done`, override ? { override_reason: override } : {}));
      setAsking(false);
      say("Marked delivered.");
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && !override && d.open_items.length) setAsking(true);
      else say(e instanceof Error ? e.message : "Could not mark it delivered.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const review = async (o: DeliveryOutput) => {
    try {
      await api.post(`/delivery-outputs/${o.id}/client-review`, {});
      onChange(await api.get<DeliveryOut>(`/deliveries/${d.id}`));
      say(`${o.preset_name} sent for client review.`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not send it for review.", { bad: true });
    }
  };

  return (
    <div data-testid="delivery" data-state={d.state}>
      <Card title={`Delivery of version ${d.version}`} meta={<Badge tone={STATE_TONE[d.state] ?? "neutral"}>{d.state}</Badge>}>
        {d.newer_cut && (
          <p className="err" role="status" data-testid="newer-cut">
            A newer cut exists (version {d.latest_version}). This delivery stays on version {d.version}.
          </p>
        )}
        <table className="ledger" data-testid="outputs">
          <thead>
            <tr>
              <th>Preset</th>
              <th>Size</th>
              <th>State</th>
              <th>Loudness</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {d.outputs.map((o) => (
              <tr key={o.id} data-output={o.preset_key} data-state={o.render?.state ?? "queued"}>
                <td>
                  {o.preset_name}
                  {typeof o.reframe.mode === "string" && <span className="muted small"> · {o.reframe.mode === "crop" ? `crop at ${Math.round(Number(o.reframe.x_center ?? 0.5) * 100)}%` : "pad"}</span>}
                </td>
                <td className="num">{o.width && o.height ? `${o.width}×${o.height}` : "–"}</td>
                <td>
                  <Badge tone={STATE_TONE[o.render?.state ?? "queued"] ?? "neutral"}>{o.render?.state ?? "queued"}</Badge>
                  {o.render?.error && <span className="err small"> {o.render.error}</span>}
                </td>
                <td className="num">{o.render?.state === "ready" ? LOUDNESS(o.render) : "–"}</td>
                <td className="row">
                  {o.render?.media && (
                    <a className="btn small" href={o.render.media.url} download>
                      Download
                    </a>
                  )}
                  {d.team &&
                    canManage &&
                    o.render?.state === "ready" &&
                    (o.client_review ? (
                      <span className="small muted" data-testid="client-review">
                        Client review: round {o.client_review.rounds}, {o.client_review.status}{" "}
                        <Button size="small" variant="quiet" onClick={() => review(o)}>
                          Send again
                        </Button>
                      </span>
                    ) : (
                      <Button size="small" onClick={() => review(o)}>
                        Send for client review
                      </Button>
                    ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <Card title="Checklist" style={{ marginTop: 18 }}>
        <ul className="checks" data-testid="checklist">
          {d.checklist.map((c) => (
            <li key={c.key} data-check={c.key} data-state={c.state}>
              {c.kind === "manual" ? (
                <label className="label row">
                  <input type="checkbox" checked={c.state === "ticked"} disabled={!canManage || done} onChange={(e) => tick(c, e.target.checked)} />
                  {c.label}
                </label>
              ) : (
                <span className="label">
                  {c.label}
                  <CheckDetail c={c} />
                </span>
              )}
              <Badge tone={STATE_TONE[c.state] ?? "neutral"}>{c.state}</Badge>
            </li>
          ))}
        </ul>
        {done ? (
          <p className="small" data-testid="delivered">
            Delivered {d.done_at ? new Date(d.done_at).toLocaleString() : ""}
            {d.override_reason ? ` anyway: “${d.override_reason}” (open: ${d.open_items.join(", ")})` : "."}
          </p>
        ) : (
          canManage && (
            <p className="row" style={{ marginTop: 14 }}>
              <Button variant="primary" onClick={() => markDone()} busy={busy} disabled={d.state !== "ready"}>
                Mark delivered
              </Button>
              {d.state === "rendering" && <span className="muted small">Outputs are still rendering.</span>}
            </p>
          )
        )}
      </Card>

      <Captions d={d} canManage={canManage && !done} />
      {canManage && <Otio timelineId={d.timeline_id} version={d.version} />}
      <p className="small muted" style={{ marginTop: 18 }}>
        This delivery renders version {d.version} of the <Link href={`${projectBase}/edit`}>cut</Link>.
      </p>

      <Dialog open={asking} onClose={() => setAsking(false)} title="Deliver with items open?">
        <p>Still open: {d.checklist.filter((c) => d.open_items.includes(c.key)).map((c) => c.label).join(", ")}.</p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (reason.trim()) void markDone(reason.trim());
          }}
        >
          <label className="field">
            <span className="label">Why deliver anyway?</span>
            <textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={3} required />
          </label>
          <div className="row">
            <Button variant="quiet" onClick={() => setAsking(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="danger" disabled={!reason.trim()} busy={busy}>
              Deliver anyway
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}

function CheckDetail({ c }: { c: CheckItem }) {
  if (c.state === "pass" || c.state === "ticked") return null;
  const det = c.detail as Record<string, unknown>;
  const bits: string[] = [];
  for (const p of (det.problems as { clip_id?: string; message?: string }[] | undefined) ?? []) bits.push(`${p.clip_id ?? ""}: ${p.message ?? ""}`);
  const clips = det.clips as string[] | undefined;
  if (clips?.length) bits.push(`needs a look: ${clips.join(", ")}`);
  for (const o of [...((det.outputs as unknown[]) ?? []), ...((det.failed as unknown[]) ?? [])])
    bits.push(typeof o === "string" ? o : String((o as { preset_key?: string; message?: string }).message ?? (o as { preset_key?: string }).preset_key ?? ""));
  if (c.key === "captions_present" && det.lines === 0) bits.push("no caption lines");
  return bits.length ? <span className="muted small"> · {bits.filter(Boolean).join("; ")}</span> : null;
}

// ---------------------------------------------------------------------------------------------- captions

function Captions({ d, canManage }: { d: DeliveryOut; canManage: boolean }) {
  const say = useToast();
  const [c, setC] = useState<CaptionsOut | null>(null);
  const [lines, setLines] = useState<Caption[]>([]);
  useEffect(() => {
    api
      .get<CaptionsOut>(`/deliveries/${d.id}/captions`)
      .then((r) => {
        setC(r);
        setLines(r.lines);
      })
      .catch(() => setC(null));
  }, [d.id]);
  if (!c) return null;
  const fps = c.fps[0] / (c.fps[1] || 1);
  const save = async () => {
    try {
      const r = await api.put<CaptionsOut>(`/deliveries/${d.id}/captions`, { lines });
      setC(r);
      setLines(r.lines);
      say("Captions saved.");
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not save the captions.", { bad: true });
    }
  };
  return (
    <Card title="Captions" meta={c.edited ? "edited" : "from the voice lines"} style={{ marginTop: 18 }} className="captions">
      {!lines.length ? (
        <p className="muted">No voice lines on this version, so no captions.</p>
      ) : (
        <table className="ledger" data-testid="captions">
          <tbody>
            {lines.map((l, i) => (
              <tr key={i}>
                <td className="num small">
                  {timecode(l.start_frame, fps)} – {timecode(l.end_frame, fps)}
                </td>
                <td>
                  {canManage ? (
                    <input className="input" aria-label={`Caption ${i + 1}`} value={l.text} onChange={(e) => setLines((ls) => ls.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))} />
                  ) : (
                    l.text
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="row" style={{ marginTop: 12 }}>
        {canManage && lines.length > 0 && (
          <Button size="small" onClick={save}>
            Save captions
          </Button>
        )}
        <a className="btn small" href={`/api/deliveries/${d.id}/captions.srt`} download>
          SRT
        </a>
        <a className="btn small" href={`/api/deliveries/${d.id}/captions.vtt`} download>
          VTT
        </a>
      </p>
    </Card>
  );
}

// -------------------------------------------------------------------------------------------------- OTIO

function Otio({ timelineId, version }: { timelineId: string; version: number }) {
  const say = useToast();
  const [withMedia, setWithMedia] = useState(false);
  const [job, setJob] = useState<string | null>(null);
  const [file, setFile] = useState<{ url: string; name: string } | null>(null);
  const go = async () => {
    setFile(null);
    try {
      const r = await api.post<{ job_id: string }>(`/timelines/${timelineId}/otio`, { version, with_media: withMedia });
      setJob(r.job_id);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not start the export.", { bad: true });
    }
  };
  const finished = async (id: string) => {
    setJob(null);
    try {
      const j = await api.get<{ result?: { asset_id?: string; filename?: string } | null }>(`/jobs/${id}`);
      if (j.result?.asset_id) {
        const u = await api.get<{ url: string }>(`/assets/${j.result.asset_id}/url`);
        setFile({ url: u.url, name: j.result.filename ?? "cut.otio" });
      }
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not fetch the export.", { bad: true });
    }
  };
  return (
    <Card title="OTIO for another editor" style={{ marginTop: 18 }}>
      <p className="row">
        <label className="row small">
          <input type="checkbox" checked={withMedia} onChange={(e) => setWithMedia(e.target.checked)} /> With media (zip)
        </label>
        <Button size="small" onClick={go} disabled={!!job}>
          Export OTIO
        </Button>
        {file && (
          <a className="btn small" href={file.url} download={file.name} data-testid="otio-file">
            Download {file.name}
          </a>
        )}
      </p>
      {job && <JobProgress key={job} jobId={job} title="OTIO export" onDone={(s) => (s === "succeeded" ? void finished(job) : (setJob(null), say(`The export ${s}.`, { bad: true })))} />}
    </Card>
  );
}
