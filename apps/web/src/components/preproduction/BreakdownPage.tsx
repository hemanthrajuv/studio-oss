// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Breakdown (Gate C): the stripboard by act and scene with each scene's beat table, the model's budgets
// beside the server's counts, cast / places / props, the run's audit, a version picker, and an element
// panel to edit, remove, relink to a library asset, or open the script lines an element came from.
// Hand edits go through the element routes, so each one is a new version "by you" that survives re-runs.

import "./prepro.css";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { GatePanel, type GateState } from "@/components/board/GatePanel";
import { useProject } from "@/components/board/ProjectShell";
import { useToast } from "@/components/Toast";
import { QuotedRun } from "./QuotedRun";
import { api, ApiError } from "@/lib/api/client";
import {
  preproApi,
  type Breakdown,
  type BreakdownData,
  type BreakdownVersion,
  type Budgets,
  type Counts,
  type Element,
  type ElementKind,
  type LibraryAsset,
  type Scene,
  type VersionRow,
} from "@/lib/preproduction/api";
import { shortDay } from "@/lib/projects";
import { useCan } from "@/lib/session/useCan";

const KIND_LABEL: Record<ElementKind, string> = { scene: "Scene", beat: "Beat", character: "Character", location: "Location", prop: "Prop" };

/** Editable fields per element kind, in the order the panel shows them. */
const FIELDS: Record<ElementKind, [string, string, "text" | "long" | "number" | "bool"][]> = {
  scene: [["heading", "Heading", "text"], ["title", "Title", "text"], ["summary", "Summary", "long"]],
  beat: [
    ["shown", "Shown", "long"], ["said", "Said", "long"], ["music", "Music", "text"], ["conveys", "Conveys", "long"],
    ["moves_forward", "Moves forward", "long"], ["iconic_frame", "Iconic frame", "long"], ["seconds", "Seconds", "number"],
  ],
  character: [["name", "Name", "text"], ["role", "Role", "text"], ["tracked", "Tracked face", "bool"], ["description", "Description", "long"]],
  location: [["name", "Name", "text"], ["description", "Description", "long"]],
  prop: [["name", "Name", "text"], ["why", "Why it matters", "long"]],
};

function stripColour(sc: Scene): string {
  const night = /NIGHT|DUSK|EVENING|DARK/i.test(`${sc.time ?? ""} ${sc.heading ?? ""}`);
  const ext = (sc.int_ext ?? sc.heading ?? "").toUpperCase().startsWith("EXT");
  return `var(--strip-${ext ? "ext" : "int"}-${night ? "night" : "day"})`;
}

const sceneSeconds = (sc: Scene) => Math.round(sc.beats.reduce((t, b) => t + (Number(b.seconds) || 0), 0));
const nameOf = (e: Element) => String(e.data.name ?? e.data.heading ?? e.data.id ?? e.key);

export function BreakdownPage({ projectId }: { projectId: string }) {
  const { project } = useProject();
  const pp = useMemo(() => preproApi(projectId), [projectId]);
  const say = useToast();
  const canEdit = useCan("content.edit", projectId);
  const canApprove = useCan("content.approve", projectId);
  const [bd, setBd] = useState<Breakdown | null>(null);
  const [versions, setVersions] = useState<VersionRow[]>([]);
  const [viewing, setViewing] = useState<BreakdownVersion | null>(null); // an older version, read only
  const [selected, setSelected] = useState<string | null>(null); // element id
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [gate, setGate] = useState<GateState | null>(null);
  const [gateKey, setGateKey] = useState(0);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const b = await pp.breakdown();
      setBd(b);
      if (b.item_id) setVersions(await pp.breakdownVersions().catch(() => []));
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load the breakdown.", { bad: true });
    }
  }, [pp, say]);

  useEffect(() => {
    void load();
  }, [load]);

  // poll while a run is working (the run button also streams the job)
  useEffect(() => {
    if (bd?.status !== "working") return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [bd?.status, load]);

  if (!bd) return <div className="pp" aria-busy="true" />;

  const latest = bd.version;
  const shown = viewing ?? latest;
  const data: BreakdownData | null = shown?.data ?? null;
  const isLatest = !viewing || viewing.id === latest?.id;
  const approved = !!shown && bd.approved_version_id === shown.id;
  const els = bd.elements;
  const byKey = (kind: ElementKind, key: string) => els.find((e) => e.kind === kind && e.key === key);
  const sel = els.find((e) => e.id === selected) ?? null;

  const pick = async (row: VersionRow) => {
    if (row.id === latest?.id) return setViewing(null);
    try {
      setViewing(await pp.version<BreakdownVersion>(row.id));
      setSelected(null);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not open that version.", { bad: true });
    }
  };

  const approve = async (passGate: boolean) => {
    if (!shown) return;
    setBusy(true);
    try {
      const r = await pp.approve(shown.id, passGate);
      if (passGate && r.gate && !r.gate.passed) say(`Version ${shown.n} approved. Gate C not passed: ${r.gate.detail ?? ""}`, { bad: true });
      else say(passGate ? `Version ${shown.n} approved and Gate C passed.` : `Version ${shown.n} approved.`);
      setGateKey((k) => k + 1);
      await load();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not approve.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const changed = async (msg: string) => {
    say(msg);
    setViewing(null);
    await load();
  };

  const allOpen = Object.values(open).some(Boolean);
  const toggleAll = () => {
    if (allOpen || !data) return setOpen({});
    const o: Record<string, boolean> = {};
    data.acts.forEach((a) => a.scenes.forEach((s) => (o[s.id] = true)));
    setOpen(o);
  };

  const people = (kind: "character" | "location" | "prop") => els.filter((e) => e.kind === kind);

  return (
    <div className="pp" data-testid="breakdown-page">
      <div className="desk">
        <article className="page">
          <div className="page-head">
            <span>
              <b>{shown ? `Breakdown, version ${shown.n}` : "Breakdown"}</b>
              {shown && ` · ${shown.by_model ? "model" : "by you"}`}
              {shown?.created_at && ` · ${shortDay(shown.created_at)}`}
              {!isLatest && " · an earlier version (read only)"}
            </span>
            {data && (
              <Button size="small" variant="quiet" onClick={toggleAll}>
                {allOpen ? "Fold all scenes" : "Open all scenes"}
              </Button>
            )}
          </div>
          {approved && (
            <div className="stamp-mark" data-testid="approved-stamp">
              APPROVED<small>v{shown!.n}</small>
            </div>
          )}
          {bd.status === "needs_a_look" && isLatest && (
            <div className="flag-tab" data-testid="needs-a-look">
              Needs a look{bd.needs_a_look_reason ? ` — ${bd.needs_a_look_reason}` : "."}
            </div>
          )}

          {!data ? (
            <EmptyState>
              {bd.script_version_id
                ? "No breakdown yet. Run one from the approved script."
                : `Approve the script of ${project.title} first; the breakdown is drawn only from the approved script.`}
            </EmptyState>
          ) : (
            <>
              {data.logline && <p className="logline">{data.logline}</p>}
              <BudgetRow budgets={(isLatest ? bd.budgets : data.budgets) ?? {}} counts={isLatest ? bd.counts : null} />
              <div className="legend" style={{ marginBottom: 10 }}>
                <span><i style={{ background: "var(--strip-int-day)" }} />Interior day</span>
                <span><i style={{ background: "var(--strip-ext-day)" }} />Exterior day</span>
                <span><i style={{ background: "var(--strip-int-night)" }} />Interior night</span>
                <span><i style={{ background: "var(--strip-ext-night)" }} />Exterior night</span>
              </div>
              <div className="board" data-testid="stripboard">
                {data.acts.map((act) => (
                  <div key={act.id}>
                    <div className="act-head">
                      <h3>{act.title}</h3>
                      {act.purpose && <p>{act.purpose}</p>}
                    </div>
                    {act.scenes.map((sc) => {
                      const el = isLatest ? byKey("scene", sc.id) : undefined;
                      return (
                        <div key={sc.id} data-scene={sc.id}>
                          <button
                            type="button"
                            className="strip"
                            style={{ ["--strip" as string]: stripColour(sc) }}
                            aria-expanded={!!open[sc.id]}
                            data-selected={!!el && el.id === selected}
                            onClick={() => {
                              setOpen({ ...open, [sc.id]: !open[sc.id] });
                              if (el) setSelected(el.id);
                            }}
                          >
                            <span className="num">{sc.id}</span>
                            <span>
                              <span className="slug">{sc.heading}</span>
                              <br />
                              <span className="sum">
                                {sc.title ? `${sc.title} — ` : ""}
                                {sc.summary}
                              </span>
                            </span>
                            <span className="len">
                              {sc.beats.length} beat{sc.beats.length === 1 ? "" : "s"} · {sceneSeconds(sc)}s
                            </span>
                          </button>
                          {open[sc.id] && (
                            <div className="beats">
                              <table className="beat-table">
                                <thead>
                                  <tr>
                                    <th>Beat</th>
                                    <th>Shown</th>
                                    <th>Said</th>
                                    <th>Music</th>
                                    <th>Conveys</th>
                                    <th>Moves forward</th>
                                    <th>Iconic frame</th>
                                    <th>s</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {sc.beats.map((b) => {
                                    const be = isLatest ? byKey("beat", b.id) : undefined;
                                    return (
                                      <tr
                                        key={b.id}
                                        className="beat"
                                        data-beat={b.id}
                                        data-selected={!!be && be.id === selected}
                                        onClick={() => be && setSelected(be.id)}
                                      >
                                        <td className="id">
                                          {b.id}
                                          {be && be.overridden.length > 0 && <span className="over" title="Changed by hand" />}
                                        </td>
                                        <td>{b.shown}</td>
                                        <td>{b.said}</td>
                                        <td>{b.music}</td>
                                        <td>{b.conveys}</td>
                                        <td>{b.moves_forward}</td>
                                        <td className="frame">{b.iconic_frame}</td>
                                        <td>{b.seconds}</td>
                                      </tr>
                                    );
                                  })}
                                </tbody>
                              </table>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ))}
              </div>

              {(["character", "location", "prop"] as const).map((kind) => {
                const title = { character: "Cast", location: "Locations", prop: "Props" }[kind];
                const list = isLatest ? people(kind) : [];
                const snap = !isLatest ? (kind === "character" ? data.cast : kind === "location" ? data.locations : data.props) : [];
                return (
                  <section key={kind} data-testid={`list-${kind}`}>
                    <h3 className="sec">{title}</h3>
                    <div className="els">
                      {list.map((e) => (
                        <button
                          key={e.id}
                          type="button"
                          className="el"
                          data-removed={e.removed}
                          data-selected={e.id === selected}
                          onClick={() => setSelected(e.id)}
                        >
                          <b>
                            {nameOf(e)}
                            {e.overridden.length > 0 && <span className="over" title="Changed by hand" />}
                          </b>
                          <small>
                            {kind === "character" && (e.data.tracked ? "tracked face · " : "")}
                            {String(e.data.role ?? e.data.description ?? e.data.why ?? "")}
                            {e.origin === "you" ? " · added by you" : ""}
                            {e.removed ? " · removed" : ""}
                          </small>
                        </button>
                      ))}
                      {snap.map((x, i) => (
                        <div key={i} className="el">
                          <b>{x.name}</b>
                        </div>
                      ))}
                      {isLatest && canEdit && <AddElement kind={kind} pp={pp} onDone={changed} />}
                    </div>
                  </section>
                );
              })}

              {(isLatest ? bd.audit : data.audit ?? []).length > 0 && (
                <div className="audit" data-testid="audit">
                  <h4>Problems found while breaking down</h4>
                  <ul>
                    {(isLatest ? bd.audit : data.audit ?? []).map((a, i) => (
                      <li key={i}>{a}</li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          )}
        </article>

        <aside>
          {canEdit && (
            <section>
              <h4>{latest ? "Run again" : "Break down the script"}</h4>
              {bd.script_version_id ? (
                <>
                  <p className="hint">
                    {latest
                      ? "A re-run keeps your corrections, additions and removals and writes a new version."
                      : "Acts, scenes and beats with budgets, drawn from the approved script."}
                  </p>
                  <BreakdownRun pp={pp} again={!!latest} working={bd.status === "working"} onDone={load} />
                </>
              ) : (
                <p className="hint">Approve the script first.</p>
              )}
            </section>
          )}

          {sel && isLatest && (
            <ElementPanel
              key={sel.id}
              el={sel}
              pp={pp}
              projectId={projectId}
              canEdit={canEdit}
              onClose={() => setSelected(null)}
              onChanged={changed}
            />
          )}

          {shown && (
            <section data-testid="breakdown-approve">
              <h4>Gate C</h4>
              {approved ? (
                <p className="hint">Version {shown.n} is the approved breakdown.</p>
              ) : canApprove ? (
                <Button
                  variant="stamp"
                  busy={busy}
                  disabled={bd.status === "working"}
                  onClick={() => approve(!gate?.passed && !!gate?.allTicked)}
                >
                  {gate && !gate.passed && gate.allTicked ? "Approve and pass Gate C" : `Approve version ${shown.n}`}
                </Button>
              ) : (
                <p className="hint">Waiting for an approver.</p>
              )}
            </section>
          )}
          <section data-testid="gate-breakdown">
            <GatePanel projectId={projectId} stageKind="breakdown" refreshKey={gateKey} onState={setGate} onChange={load} />
          </section>

          {versions.length > 0 && (
            <section>
              <h4>Versions</h4>
              <ul className="vlist" aria-label="Versions">
                {[...versions].reverse().map((v) => (
                  <li key={v.id}>
                    <button type="button" aria-current={v.id === shown?.id} onClick={() => pick(v)}>
                      v{v.n} · {v.by_model ? "model" : v.by_user?.name ?? "by you"}
                      {v.approved ? " · approved" : ""}
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </aside>
      </div>
    </div>
  );
}

function BudgetRow({ budgets, counts }: { budgets: Budgets; counts: Counts | null }) {
  const cell = (label: string, model: number | undefined, counted: number | undefined, fmt = (n: number) => String(n)) => (
    <div data-budget={label}>
      <b>{model == null ? "—" : fmt(model)}</b>
      <span>{label}</span>
      {counted != null && (
        <span className="counted" data-differs={model != null && Math.abs(counted - model) > 0.5} title="Counted by Studio from the beats and cast">
          counted: {fmt(counted)}
        </span>
      )}
    </div>
  );
  return (
    <div className="budgets" data-testid="budgets">
      {cell("minutes", budgets.runtime_seconds, counts?.runtime_seconds, (n) => (n / 60).toFixed(1))}
      {cell("tracked faces", budgets.tracked_faces, counts?.tracked_faces)}
      {cell("voiceover", budgets.vo_share_percent, counts?.vo_share_percent, (n) => `${n}%`)}
      {cell("thesis lines", budgets.thesis_lines, undefined)}
      {cell("longest despair run", budgets.longest_despair_chain, undefined)}
    </div>
  );
}

function BreakdownRun({ pp, again, working, onDone }: { pp: ReturnType<typeof preproApi>; again: boolean; working: boolean; onDone: () => void }) {
  return (
    <QuotedRun
      label={again ? "Run the breakdown again" : "Break down the script"}
      variant="primary"
      disabled={working}
      quote={pp.breakdownEstimate}
      run={pp.runBreakdown}
      onDone={onDone}
    />
  );
}

function AddElement({ kind, pp, onDone }: { kind: "character" | "location" | "prop"; pp: ReturnType<typeof preproApi>; onDone: (m: string) => void }) {
  const say = useToast();
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const add = async () => {
    if (!name.trim()) return;
    setBusy(true);
    try {
      await pp.addElement(kind, { name: name.trim() });
      setName("");
      onDone(`Added ${name.trim()}.`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not add it.", { bad: true });
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="el" style={{ cursor: "default" }}>
      <input
        className="input"
        aria-label={`New ${KIND_LABEL[kind].toLowerCase()}`}
        placeholder={`Add a ${KIND_LABEL[kind].toLowerCase()}`}
        value={name}
        onChange={(e) => setName(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && add()}
      />
      <Button size="small" onClick={add} busy={busy} disabled={!name.trim()} style={{ marginTop: 6 }}>
        Add
      </Button>
    </div>
  );
}

function ElementPanel({
  el,
  pp,
  projectId,
  canEdit,
  onClose,
  onChanged,
}: {
  el: Element;
  pp: ReturnType<typeof preproApi>;
  projectId: string;
  canEdit: boolean;
  onClose: () => void;
  onChanged: (msg: string) => Promise<void>;
}) {
  const say = useToast();
  const fields = FIELDS[el.kind];
  const [draft, setDraft] = useState<Record<string, unknown>>(() => Object.fromEntries(fields.map(([k]) => [k, el.data[k] ?? ""])));
  const [busy, setBusy] = useState(false);
  const [lines, setLines] = useState<{ n: number; text: string }[] | null>(null);
  const [assets, setAssets] = useState<LibraryAsset[] | null>(null);

  const dirty = fields.some(([k]) => String(draft[k] ?? "") !== String(el.data[k] ?? ""));
  const label = `${KIND_LABEL[el.kind]} ${nameOf(el)}`;

  const save = async () => {
    const changes: Record<string, unknown> = {};
    for (const [k, , t] of fields) {
      if (String(draft[k] ?? "") === String(el.data[k] ?? "")) continue;
      changes[k] = t === "number" ? Number(draft[k]) : t === "bool" ? !!draft[k] : draft[k];
    }
    setBusy(true);
    try {
      const r = await pp.editElement(el.id, changes);
      await onChanged(`Saved as breakdown version ${r.version.n}.`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not save.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    try {
      const r = await pp.removeElement(el.id);
      onClose();
      await onChanged(`Removed ${nameOf(el)} (version ${r.version.n}). A re-run will not bring it back.`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not remove it.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const restore = async () => {
    setBusy(true);
    try {
      await pp.addElement(el.kind, { ...el.data }, el.parent_key);
      await onChanged(`Restored ${nameOf(el)}.`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not restore it.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const openLines = async () => {
    if (!el.script_version_id || el.line_start == null) return;
    try {
      const v = await pp.version<{ body: string }>(el.script_version_id);
      const all = (v.body ?? "").split("\n");
      const from = el.line_start;
      const to = el.line_end ?? el.line_start;
      setLines(all.slice(from - 1, to).map((text, i) => ({ n: from + i, text })));
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not open the script.", { bad: true });
    }
  };

  const loadAssets = async () => {
    try {
      const kind = el.kind;
      const r = await api.get<LibraryAsset[] | { assets: LibraryAsset[] }>(`/library/assets?kind=${kind}&project_id=${encodeURIComponent(projectId)}`);
      setAssets(Array.isArray(r) ? r : r.assets);
    } catch (e) {
      setAssets([]);
      if (!(e instanceof ApiError && e.status === 404)) say(e instanceof Error ? e.message : "Could not load the library.", { bad: true });
    }
  };

  const relink = async (assetId: string | null) => {
    setBusy(true);
    try {
      const r = await pp.relinkElement(el.id, assetId);
      await onChanged(`Linked (breakdown version ${r.version.n}).`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not link it.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const linkable = el.kind === "character" || el.kind === "location" || el.kind === "prop";

  return (
    <section className="panel" data-testid="element-panel" aria-label={label}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h4>{label}</h4>
        <Button size="small" variant="quiet" onClick={onClose} aria-label="Close">
          ×
        </Button>
      </div>
      <p className="hint">
        {el.origin === "you" ? "Added by you." : "From the model."}
        {el.overridden.length > 0 && ` Changed by hand: ${el.overridden.join(", ")}.`}
        {el.removed && " Removed: re-runs will not bring it back."}
      </p>
      {fields.map(([k, lab, t]) => (
        <div className="field" key={k}>
          <label htmlFor={`f-${k}`}>{lab}</label>
          {t === "long" ? (
            <textarea id={`f-${k}`} value={String(draft[k] ?? "")} disabled={!canEdit || el.removed} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} />
          ) : t === "bool" ? (
            <input id={`f-${k}`} type="checkbox" checked={!!draft[k]} disabled={!canEdit || el.removed} onChange={(e) => setDraft({ ...draft, [k]: e.target.checked })} />
          ) : (
            <input
              id={`f-${k}`}
              className="input"
              type={t === "number" ? "number" : "text"}
              value={String(draft[k] ?? "")}
              disabled={!canEdit || el.removed}
              onChange={(e) => setDraft({ ...draft, [k]: e.target.value })}
            />
          )}
        </div>
      ))}
      {canEdit && !el.removed && (
        <div className="row" style={{ gap: 6 }}>
          <Button variant="primary" size="small" onClick={save} busy={busy} disabled={!dirty}>
            Save
          </Button>
          <Button variant="danger" size="small" onClick={remove} busy={busy}>
            Remove
          </Button>
        </div>
      )}
      {canEdit && el.removed && (
        <Button size="small" onClick={restore} busy={busy}>
          Add it back
        </Button>
      )}

      <h4 style={{ marginTop: 14 }}>Script lines</h4>
      {el.line_start == null ? (
        <p className="hint">No script link.</p>
      ) : (
        <>
          <Button size="small" variant="quiet" onClick={openLines}>
            Open lines {el.line_start}
            {el.line_end && el.line_end !== el.line_start ? `–${el.line_end}` : ""}
          </Button>
          {lines && (
            <pre className="script-lines" data-testid="script-lines">
              {lines.map((l) => (
                <div key={l.n}>
                  <span className="ln">{l.n}</span>
                  {l.text}
                </div>
              ))}
            </pre>
          )}
        </>
      )}

      {linkable && canEdit && !el.removed && (
        <>
          <h4 style={{ marginTop: 14 }}>Library asset</h4>
          <p className="hint">{el.asset_id ? "Linked to a library asset." : "Not linked yet; setting up cards makes a project asset."}</p>
          {assets === null ? (
            <Button size="small" variant="quiet" onClick={loadAssets}>
              Link to an existing asset…
            </Button>
          ) : assets.length === 0 ? (
            <p className="hint">No {el.kind} assets in the library yet.</p>
          ) : (
            <select
              className="input"
              aria-label="Library asset"
              value={el.asset_id ?? ""}
              onChange={(e) => relink(e.target.value || null)}
              disabled={busy}
            >
              <option value="">Not linked</option>
              {assets.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                  {a.state ? ` (${a.state})` : ""}
                  {a.project_id ? "" : " · company"}
                </option>
              ))}
            </select>
          )}
        </>
      )}
    </section>
  );
}
