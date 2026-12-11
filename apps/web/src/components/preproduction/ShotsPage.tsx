// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Shots: one table per scene in film order, made from the approved scene cards' shot plans. A row opens
// the side panel: edit the plan, split a shot that holds more than one action, take or keep a newer card
// plan when the shot needs a look, and the shot's history. Codes link to the shot workspace
// (generation-core), and each row shows the model suggested for its complexity band.

import "./prepro.css";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { useToast } from "@/components/Toast";
import { api } from "@/lib/api/client";
import { preproApi, shotRoutes, type Breakdown, type Shot, type ShotPlan, type ShotRevision } from "@/lib/preproduction/api";
import { useCan } from "@/lib/session/useCan";
import { factorText, groupShots } from "./shared";

interface Suggestion {
  shot_id: string;
  model_id: string | null;
  source: string | null;
}

const msg = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

export function ShotsPage({ projectId }: { projectId: string }) {
  const pp = useMemo(() => preproApi(projectId), [projectId]);
  const say = useToast();
  const canEdit = useCan("content.edit", projectId);
  const [shots, setShots] = useState<Shot[] | null>(null);
  const [bd, setBd] = useState<Breakdown | null>(null);
  const [models, setModels] = useState<Map<string, Suggestion>>(new Map());
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [waiting, setWaiting] = useState<string[]>([]);

  const load = useCallback(async () => {
    try {
      const [s, b] = await Promise.all([pp.shots(), pp.breakdown().catch(() => null)]);
      setShots(s);
      setBd(b);
      api
        .get<Suggestion[]>(`/projects/${encodeURIComponent(projectId)}/shots/model-suggestions`)
        .then((r) => setModels(new Map(r.map((x) => [x.shot_id, x]))))
        .catch(() => setModels(new Map()));
    } catch (e) {
      say(msg(e, "Could not load the shots."), { bad: true });
      setShots([]);
    }
  }, [pp, projectId, say]);

  useEffect(() => {
    void load();
  }, [load]);

  const fromCards = async () => {
    setBusy(true);
    try {
      const r = await pp.shotsFromCards();
      setWaiting(r.waiting);
      say(r.created.length ? `Created ${r.created.length} shot${r.created.length === 1 ? "" : "s"} from the scene cards.` : "Every planned beat already has a shot.");
      await load();
    } catch (e) {
      say(msg(e, "Could not create the shots."), { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const groups = useMemo(() => groupShots(shots ?? [], bd), [shots, bd]);
  const selected = shots?.find((s) => s.id === open) ?? null;
  const total = (shots ?? []).reduce((t, s) => t + s.seconds, 0);

  return (
    <div className="pp" data-testid="shots-page">
      <div className="desk">
        <article className="page">
          <h1 className="title">Shots</h1>
          <p className="lede">
            One shot per beat, planned on the scene cards.{" "}
            {shots && shots.length > 0 && (
              <span data-testid="shots-total">
                {shots.length} shots · {Math.round(total)} s
              </span>
            )}
          </p>
          {waiting.length > 0 && <p className="hint">Waiting for an approved card: {waiting.join(", ")}.</p>}

          {shots === null ? (
            <div aria-busy="true" />
          ) : !shots.length ? (
            <EmptyState>No shots yet. Approve the scene cards, then create the shots from their plans.</EmptyState>
          ) : (
            <table className="shots" data-testid="shots-table">
              <thead>
                <tr>
                  <th>Shot</th>
                  <th>Action</th>
                  <th>Size · angle · lens</th>
                  <th>Move</th>
                  <th>Seconds</th>
                  <th>Complexity</th>
                  <th>Model</th>
                </tr>
              </thead>
              <tbody>
                {groups.map((g) => [
                  <tr key={`scene-${g.id}`} className="scene-row">
                    <td colSpan={7}>
                      {g.number && `${g.number}. `}
                      {g.heading}
                    </td>
                  </tr>,
                  ...g.shots.map((s) => (
                    <tr key={s.id} data-shot={s.code} aria-selected={open === s.id} onClick={() => setOpen(s.id)} style={{ cursor: "pointer" }}>
                      <td className="code">
                        <Link href={shotRoutes(projectId, s.id).href} onClick={(e) => e.stopPropagation()}>
                          {s.code}
                        </Link>
                        {s.needs_look && (
                          <span className="flag-tab" title="The scene card has a newer plan" style={{ marginLeft: 6 }}>
                            needs a look
                          </span>
                        )}
                      </td>
                      <td>
                        {s.action}
                        {s.one_action_warning && <div className="warn">{s.one_action_warning}</div>}
                      </td>
                      <td>{[s.size, s.angle, s.lens_mm ? `${s.lens_mm} mm` : null].filter(Boolean).join(" · ")}</td>
                      <td>{s.move}</td>
                      <td>{s.seconds}</td>
                      <td>
                        {s.complexity_band && (
                          <span className="band" data-band={s.complexity_band} title={factorText(s.complexity_factors as Record<string, unknown>)}>
                            {s.complexity_band}
                          </span>
                        )}
                      </td>
                      <td className="hint" data-testid="model">
                        {models.get(s.id)?.model_id ?? ""}
                      </td>
                    </tr>
                  )),
                ])}
              </tbody>
            </table>
          )}
        </article>

        <aside>
          {canEdit && (
            <section>
              <h4>From the scene cards</h4>
              <p className="hint">Creates a shot for every beat plan on an approved scene card that has none yet.</p>
              <Button variant="primary" onClick={fromCards} busy={busy}>
                Create shots from the scene cards
              </Button>
            </section>
          )}
          {selected && <ShotPanel key={selected.id} projectId={projectId} shot={selected} canEdit={canEdit} onChange={load} />}
        </aside>
      </div>
    </div>
  );
}

const FIELDS: { f: keyof Shot; label: string; type?: "number" | "textarea" }[] = [
  { f: "action", label: "Action", type: "textarea" },
  { f: "size", label: "Size" },
  { f: "angle", label: "Angle" },
  { f: "lens_mm", label: "Lens (mm)", type: "number" },
  { f: "move", label: "Camera move" },
  { f: "light", label: "Light" },
  { f: "seconds", label: "Seconds", type: "number" },
  { f: "keyframe_prompt", label: "Keyframe prompt", type: "textarea" },
  { f: "motion_prompt", label: "Motion prompt", type: "textarea" },
];

function ShotPanel({ projectId, shot, canEdit, onChange }: { projectId: string; shot: Shot; canEdit: boolean; onChange: () => Promise<void> }) {
  const r = useMemo(() => shotRoutes(projectId, shot.id), [projectId, shot.id]);
  const say = useToast();
  const [form, setForm] = useState<Record<string, string>>(() =>
    Object.fromEntries(FIELDS.map(({ f }) => [f, shot[f] == null ? "" : String(shot[f])])),
  );
  const [keep, setKeep] = useState(shot.keep_length);
  const [plan, setPlan] = useState<ShotPlan | null>(null);
  const [history, setHistory] = useState<ShotRevision[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    if (shot.needs_look) r.plan().then(setPlan, () => setPlan(null));
  }, [r, shot.needs_look]);

  const run = async (key: string, f: () => Promise<unknown>, done: string) => {
    setBusy(key);
    try {
      await f();
      say(done);
      await onChange();
    } catch (e) {
      say(msg(e, "That did not work."), { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const save = (e: FormEvent) => {
    e.preventDefault();
    const changed: Record<string, unknown> = {};
    for (const { f, type } of FIELDS) {
      const before = shot[f] == null ? "" : String(shot[f]);
      if (form[f] === before) continue;
      changed[f] = type === "number" ? (form[f] === "" ? null : Number(form[f])) : form[f] === "" && f !== "action" ? null : form[f];
    }
    if (keep !== shot.keep_length) changed.keep_length = keep;
    if (!Object.keys(changed).length) return;
    void run("save", () => r.patch(changed as Partial<Shot>), `Saved shot ${shot.code}.`);
  };

  return (
    <section className="panel" data-testid="shot-panel">
      <h4>
        Shot {shot.code} <span className="hint">· {shot.status}</span>
      </h4>

      {shot.needs_look && plan && (
        <div data-testid="plan-diff" style={{ marginBottom: 12 }}>
          <p className="hint">
            Scene card v{plan.card_n} has a new plan for this beat{plan.from_n ? ` (this shot came from v${plan.from_n})` : ""}.
          </p>
          <table className="shots">
            <tbody>
              {plan.fields.map((d) => (
                <tr key={d.field}>
                  <td>{d.field.replace(/_/g, " ")}</td>
                  <td>
                    <s>{String(d.current ?? "")}</s>
                  </td>
                  <td>
                    <b>{String(d.proposed ?? "")}</b>
                  </td>
                  {canEdit && (
                    <td>
                      <Button size="small" variant="quiet" onClick={() => run(`f-${d.field}`, () => r.acceptPlan([d.field]), `Took the new ${d.field}.`)}>
                        Take
                      </Button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          {canEdit && (
            <div style={{ display: "flex", gap: 6, marginTop: 6 }}>
              <Button size="small" variant="primary" onClick={() => run("accept", () => r.acceptPlan(), "Took the new plan.")} busy={busy === "accept"}>
                Take the new plan
              </Button>
              <Button size="small" onClick={() => run("dismiss", () => r.dismissPlan(), "Kept the shot as it is.")} busy={busy === "dismiss"}>
                Keep as it is
              </Button>
            </div>
          )}
        </div>
      )}

      {shot.one_action_warning && (
        <div style={{ marginBottom: 12 }}>
          <p className="warn">{shot.one_action_warning}</p>
          {canEdit && (
            <Button size="small" onClick={() => run("split", () => r.split(), `Split shot ${shot.code}.`)} busy={busy === "split"}>
              Split into one shot per action
            </Button>
          )}
        </div>
      )}

      {shot.complexity_band && (
        <p className="hint">
          Complexity <span className="band" data-band={shot.complexity_band}>{shot.complexity_band}</span>{" "}
          {shot.complexity != null && `(${shot.complexity.toFixed(2)})`}: {factorText(shot.complexity_factors as Record<string, unknown>) || "no raising factors"}
        </p>
      )}

      <form onSubmit={save}>
        {FIELDS.map(({ f, label, type }) => (
          <div className="field" key={f}>
            <label htmlFor={`shot-${f}`}>{label}</label>
            {type === "textarea" ? (
              <textarea id={`shot-${f}`} value={form[f]} disabled={!canEdit} onChange={(e) => setForm({ ...form, [f]: e.target.value })} />
            ) : (
              <input
                id={`shot-${f}`}
                className="input"
                type={type ?? "text"}
                step={type === "number" ? "any" : undefined}
                value={form[f]}
                disabled={!canEdit}
                onChange={(e) => setForm({ ...form, [f]: e.target.value })}
              />
            )}
          </div>
        ))}
        <label className="hint" style={{ display: "flex", gap: 6, alignItems: "center" }}>
          <input type="checkbox" checked={keep} disabled={!canEdit} onChange={(e) => setKeep(e.target.checked)} />
          Keep length when snapping to the music
        </label>
        {canEdit && (
          <div style={{ display: "flex", gap: 6, marginTop: 8 }}>
            <Button type="submit" variant="primary" busy={busy === "save"}>
              Save
            </Button>
            <Button variant="quiet" onClick={() => run("archive", () => api.post(`/shots/${encodeURIComponent(shot.id)}/archive`), `Archived shot ${shot.code}.`)}>
              Archive
            </Button>
          </div>
        )}
      </form>

      <h4 style={{ marginTop: 16 }}>History</h4>
      {history === null ? (
        <Button size="small" variant="quiet" onClick={() => r.revisions().then(setHistory, (e) => say(msg(e, "Could not load the history."), { bad: true }))}>
          Show history
        </Button>
      ) : (
        <ul className="vlist" aria-label="History">
          {history
            .slice()
            .reverse()
            .map((h) => (
              <li key={h.id}>
                <b>{h.reason.replace(/_/g, " ")}</b> <span className="hint">{new Date(h.at).toLocaleString()}</span>
                <div className="hint">{Object.keys(h.after ?? {}).join(", ")}</div>
              </li>
            ))}
          {!history.length && <li className="hint">No changes yet.</li>}
        </ul>
      )}
    </section>
  );
}
