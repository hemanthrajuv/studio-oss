// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// workflows 3.3: /workflows/[id], the template editor. Ordered step rows with model, prompt and gate pickers;
// "Save as version" with a note (append-only versions; a stale base is a conflict that shows the latest);
// a versions drawer with the diff against the open version; "Build with the copilot", which drafts a
// definition through POST /workflow-templates/draft and shows its diff before it is taken into the editor.
// The built-in Film pipeline is read-only: it offers a clone instead.

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useId, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { useJob } from "@/components/JobProgress";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import "@/components/board/board.css"; // .ledger, .drawer
import "@/components/generation/generation.css"; // .quote-warn, .checks
import { api, ApiError } from "@/lib/api/client";
import { useCan } from "@/lib/session/useCan";
import {
  diffDefs,
  gateLabel,
  workflows,
  type Definition,
  type Diff,
  type DraftResult,
  type GateType,
  type Problem,
  type StepDef,
  type StepKind,
  type TemplateDetail,
} from "@/lib/workflows/api";

interface Rubric {
  key: string;
  title: string;
}

const clone = <T,>(x: T): T => JSON.parse(JSON.stringify(x)) as T;

export function WorkflowEditor({ templateId }: { templateId: string }) {
  const canRun = useCan("workflows.run");
  const canManage = useCan("workflows.manage");
  const router = useRouter();
  const params = useSearchParams();
  const say = useToast();
  const [t, setT] = useState<TemplateDetail | null>(null);
  const [missing, setMissing] = useState(false);
  const [kinds, setKinds] = useState<Map<string, StepKind>>(new Map());
  const [rubrics, setRubrics] = useState<Rubric[]>([]);
  const [base, setBase] = useState(0); // the version the edit started from
  const [def, setDef] = useState<Definition | null>(null);
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [problems, setProblems] = useState<Problem[]>([]);
  const [conflict, setConflict] = useState<number | null>(null);
  const [drawer, setDrawer] = useState(false);
  const [copilot, setCopilot] = useState(params.get("copilot") === "1");

  const load = useCallback(
    async (open?: number) => {
      try {
        const d = await workflows.template(templateId);
        setT(d);
        const v = d.versions.find((x) => x.version === (open ?? d.latest_version)) ?? d.versions.at(-1)!;
        setBase(v.version);
        setDef(clone(v.definition));
        setProblems([]);
        setConflict(null);
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) setMissing(true);
        else say(e instanceof Error ? e.message : "Could not load the workflow.", { bad: true });
      }
    },
    [templateId, say],
  );

  useEffect(() => {
    if (!canRun) return;
    void load();
    workflows.kinds().then((ks) => setKinds(new Map(ks.map((k) => [k.name, k]))), () => undefined);
    api.get<Rubric[]>("/rubrics").then(setRubrics, () => undefined);
  }, [canRun, load]);

  if (!canRun) {
    return (
      <WorkspaceShell>
        <div className="wide">
          <EmptyState>Workflows are for the people who run the production: owners, producers and directors.</EmptyState>
        </div>
      </WorkspaceShell>
    );
  }
  if (missing) {
    return (
      <WorkspaceShell>
        <div className="wide">
          <EmptyState action={<Link className="btn" href="/workflows">All workflows</Link>}>There is no such workflow here.</EmptyState>
        </div>
      </WorkspaceShell>
    );
  }
  if (!t || !def) {
    return (
      <WorkspaceShell>
        <div className="wide" aria-busy="true" />
      </WorkspaceShell>
    );
  }

  const readOnly = t.builtin || !canManage || t.archived;
  const opened = t.versions.find((v) => v.version === base)!;
  const dirty = JSON.stringify(def) !== JSON.stringify(opened.definition);
  const setStep = (i: number, s: StepDef) => setDef({ ...def, steps: def.steps.map((x, j) => (j === i ? s : x)) });

  const cloneIt = async () => {
    try {
      const c = await workflows.clone(t.id, base);
      router.push(`/workflows/${encodeURIComponent(c.id)}`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not clone it.", { bad: true });
    }
  };

  const save = async () => {
    setSaving(true);
    setProblems([]);
    setConflict(null);
    try {
      const v = await workflows.save(t.id, base, def, note.trim());
      say(`Saved as version ${v.version}.`);
      setNote("");
      await load(v.version);
    } catch (e) {
      const body = (e instanceof ApiError ? e.body : null) as { error?: string; problems?: Problem[]; latest?: { version: number } } | null;
      if (body?.error === "version_conflict") setConflict(body.latest?.version ?? null);
      else if (body?.problems?.length) setProblems(body.problems);
      else say(e instanceof Error ? e.message : "Could not save.", { bad: true });
    } finally {
      setSaving(false);
    }
  };

  return (
    <WorkspaceShell>
      <div className="wide" data-testid="workflow-editor">
        <p className="small">
          <Link href="/workflows">Workflows</Link> /
        </p>
        <div className="page-head">
          <h1 className="big">{t.name}</h1>
          <span className="row">
            <span className="muted" data-testid="open-version">
              version {base} of {t.latest_version}
            </span>
            <Button size="small" onClick={() => setDrawer(true)}>
              Versions ({t.version_count})
            </Button>
            {!readOnly && (
              <Button size="small" variant={copilot ? "stamp" : "default"} onClick={() => setCopilot(!copilot)} aria-expanded={copilot}>
                Build with the copilot
              </Button>
            )}
          </span>
        </div>
        {t.builtin && (
          <p className="quote-warn" role="status" data-testid="builtin-note">
            The Film pipeline is built in and cannot be changed.{" "}
            {canManage && (
              <Button size="small" onClick={() => void cloneIt()}>
                Clone it to make your own
              </Button>
            )}
          </p>
        )}
        {t.description && <p className="hint">{t.description}</p>}

        {copilot && !readOnly && (
          <CopilotPanel templateId={t.id} version={base} current={def} onAccept={(d) => setDef(d)} onClose={() => setCopilot(false)} />
        )}

        <Card title="Steps" meta={`${def.steps.length} steps · run in this order · up to ${def.defaults?.max_rounds ?? 3} rounds each`}>
          <table className="ledger" data-testid="steps">
            <thead>
              <tr>
                <th>#</th>
                <th>Step</th>
                <th>Model</th>
                <th>Prompt</th>
                <th>Gate</th>
              </tr>
            </thead>
            <tbody>
              {def.steps.map((s, i) => (
                <StepRow key={s.key} n={i + 1} step={s} kind={kinds.get(s.kind)} rubrics={rubrics} readOnly={readOnly} onChange={(x) => setStep(i, x)} />
              ))}
            </tbody>
          </table>
        </Card>

        {problems.length > 0 && (
          <div className="err" role="alert" data-testid="problems">
            Not saved. Fix these first:
            <ul>
              {problems.map((p, i) => (
                <li key={i}>
                  {p.step ? <b>{p.step}</b> : null}
                  {p.field ? ` (${p.field})` : ""}: {p.problem}
                </li>
              ))}
            </ul>
          </div>
        )}
        {conflict !== null && (
          <p className="err" role="alert" data-testid="conflict">
            Someone saved version {conflict} while you were editing; your changes were not saved.{" "}
            <Button size="small" onClick={() => void load(conflict)}>
              Open version {conflict}
            </Button>
          </p>
        )}

        {!readOnly && (
          <div className="row" style={{ marginTop: 14, alignItems: "flex-end" }}>
            <Field label="What changed" htmlFor="wf-note">
              <Input id="wf-note" value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Script on Opus" />
            </Field>
            <Button variant="primary" busy={saving} disabled={!dirty} onClick={() => void save()}>
              Save as version {t.latest_version + 1}
            </Button>
            {dirty && (
              <Button variant="quiet" onClick={() => setDef(clone(opened.definition))}>
                Discard changes
              </Button>
            )}
          </div>
        )}
      </div>
      {drawer && <VersionsDrawer t={t} open={base} current={def} onOpen={(n) => void load(n).then(() => setDrawer(false))} onClose={() => setDrawer(false)} />}
    </WorkspaceShell>
  );
}

function StepRow({
  n,
  step,
  kind,
  rubrics,
  readOnly,
  onChange,
}: {
  n: number;
  step: StepDef;
  kind: StepKind | undefined;
  rubrics: Rubric[];
  readOnly: boolean;
  onChange: (s: StepDef) => void;
}) {
  const id = useId();
  const g = step.gate;
  const setGate = (type: GateType) =>
    onChange({
      ...step,
      gate:
        type === "none"
          ? { type, rubric_id: null, pass_score: null, stage_gate: null, rubric_version_id: null }
          : { ...g, type, rubric_id: g.rubric_id ?? (type === "judge" ? rubrics[0]?.key ?? null : null), pass_score: g.pass_score ?? (type === "judge" ? 0.7 : null) },
    });
  const name = step.title || kind?.title || step.key;
  return (
    <tr data-step={step.key}>
      <td className="num">{n}</td>
      <td>
        <b>{name}</b> {kind?.paid && <Badge tone="flag">paid</Badge>}
        <div className="small muted">
          {kind?.title ?? step.kind}
          {step.after.length > 0 && ` · after ${step.after.join(", ")}`}
        </div>
      </td>
      <td>
        {kind && kind.models.length > 0 ? (
          <select
            className="input"
            aria-label={`Model for ${name}`}
            value={step.model ?? ""}
            disabled={readOnly}
            onChange={(e) => onChange({ ...step, model: e.target.value || null })}
          >
            <option value="">Workspace default</option>
            {kind.models.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        ) : (
          <span className="muted small">No model setting</span>
        )}
      </td>
      <td>
        {kind && kind.prompt_kinds.length > 0 ? (
          <span className="small">{step.prompt ? `${step.prompt.prompt_id}${step.prompt.pin_version ? " (pinned)" : " (live)"}` : "Live library prompt"}</span>
        ) : (
          <span className="muted small" title="This step writes its own brief; it takes no library prompt yet.">
            Its own brief
          </span>
        )}
      </td>
      <td>
        {readOnly ? (
          <span className="small">{gateLabel(g)}</span>
        ) : (
          <div className="row" style={{ flexWrap: "wrap" }}>
            <select className="input" aria-label={`Gate for ${name}`} value={g.type} onChange={(e) => setGate(e.target.value as GateType)}>
              <option value="none">None</option>
              <option value="human">A person{g.stage_gate ? ` (${g.stage_gate})` : ""}</option>
              <option value="judge">Judge</option>
            </select>
            {g.type !== "none" && (
              <>
                <select
                  className="input"
                  id={`${id}-rubric`}
                  aria-label={`Rubric for ${name}`}
                  value={g.rubric_id ?? ""}
                  onChange={(e) => onChange({ ...step, gate: { ...g, rubric_id: e.target.value || null, pass_score: e.target.value ? g.pass_score ?? 0.7 : null } })}
                >
                  {g.type === "human" && <option value="">No rubric</option>}
                  {rubrics.map((r) => (
                    <option key={r.key} value={r.key}>
                      {r.title}
                    </option>
                  ))}
                </select>
                {g.rubric_id && (
                  <Input
                    type="number"
                    min={0}
                    max={1}
                    step={0.05}
                    style={{ width: 80 }}
                    aria-label={`Pass score for ${name}`}
                    value={g.pass_score ?? ""}
                    onChange={(e) => onChange({ ...step, gate: { ...g, pass_score: e.target.value === "" ? null : Number(e.target.value) } })}
                  />
                )}
              </>
            )}
          </div>
        )}
      </td>
    </tr>
  );
}

/** The steps a diff touches, in words. */
export function DiffView({ diff, testid }: { diff: Diff; testid?: string }) {
  const show = (v: unknown) => (v === null || v === undefined ? "—" : typeof v === "string" ? v : JSON.stringify(v));
  const none = !diff.added.length && !diff.removed.length && !diff.changed.length && !diff.order_changed;
  return (
    <div className="small" data-testid={testid}>
      {none && <p className="muted">No differences.</p>}
      {diff.added.length > 0 && <p>Added: {diff.added.join(", ")}</p>}
      {diff.removed.length > 0 && <p>Removed: {diff.removed.join(", ")}</p>}
      {diff.order_changed && <p>The order of the steps changed.</p>}
      {diff.changed.length > 0 && (
        <ul className="vlist">
          {diff.changed.map((c) => (
            <li key={c.key} data-changed={c.key}>
              <b>{c.key}</b>:{" "}
              {Object.entries(c.fields)
                .map(([f, { from, to }]) => `${f} ${show(from)} → ${show(to)}`)
                .join("; ")}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function VersionsDrawer({
  t,
  open,
  current,
  onOpen,
  onClose,
}: {
  t: TemplateDetail;
  open: number;
  current: Definition;
  onOpen: (n: number) => void;
  onClose: () => void;
}) {
  const [pick, setPick] = useState(Math.max(1, open - 1));
  const other = t.versions.find((v) => v.version === pick);
  return (
    <aside className="drawer" aria-label="Versions" data-testid="versions">
      <Button variant="quiet" size="small" className="close" onClick={onClose} aria-label="Close versions">
        ×
      </Button>
      <h2>Versions</h2>
      <ol className="vlist" reversed>
        {[...t.versions].reverse().map((v) => (
          <li key={v.version} data-version={v.version}>
            <label className="row small">
              <input type="radio" name="wf-version" checked={pick === v.version} onChange={() => setPick(v.version)} />
              <b>v{v.version}</b> {v.note || (v.version === 1 && t.source_template_id ? "Cloned" : "")}
              {v.created_at && <span className="muted">· {new Date(v.created_at).toLocaleString()}</span>}
              {v.version === open && <Badge tone="stamp">open</Badge>}
            </label>
            {v.version !== open && (
              <Button size="small" variant="quiet" onClick={() => onOpen(v.version)}>
                Open v{v.version}
              </Button>
            )}
          </li>
        ))}
      </ol>
      {other && (
        <>
          <h4>
            v{pick} → what is open
          </h4>
          <DiffView diff={diffDefs(other.definition, current)} testid="version-diff" />
        </>
      )}
    </aside>
  );
}

function CopilotPanel({
  templateId,
  version,
  current,
  onAccept,
  onClose,
}: {
  templateId: string;
  version: number;
  current: Definition;
  onAccept: (d: Definition) => void;
  onClose: () => void;
}) {
  const say = useToast();
  const [text, setText] = useState("");
  const [job, setJob] = useState<string | null>(null);
  const [result, setResult] = useState<DraftResult | null>(null);
  const view = useJob(job, undefined, (state) => {
    if (state !== "succeeded") {
      say("The copilot could not draft it.", { bad: true });
      setJob(null);
      return;
    }
    api.get<{ result: DraftResult }>(`/jobs/${job}`).then(
      (j) => {
        setResult(j.result);
        setJob(null);
      },
      () => setJob(null),
    );
  });

  const ask = async () => {
    setResult(null);
    try {
      const j = await workflows.draft(text.trim(), { template_id: templateId, version });
      setJob(j.id);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not ask the copilot.", { bad: true });
    }
  };

  return (
    <Card title="Build with the copilot" data-testid="copilot-panel">
      <Field label="Describe the workflow you want" htmlFor="wf-describe" hint="The copilot starts from what is open and shows what it would change. Nothing is saved until you save a version.">
        <textarea id="wf-describe" className="input" rows={3} value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. a music video: no critique, a judge on the keyframes" />
      </Field>
      <div className="row">
        <Button busy={!!job} disabled={!text.trim() || !!job} onClick={() => void ask()}>
          Draft it
        </Button>
        <Button variant="quiet" onClick={onClose}>
          Close
        </Button>
        {job && <span className="muted small">{view.state === "running" ? "Drafting…" : "Waiting…"}</span>}
      </div>
      {result && (
        <div data-testid="copilot-proposal" style={{ marginTop: 12 }}>
          {result.valid && result.definition ? (
            <>
              <DiffView diff={result.diff ?? diffDefs(current, result.definition)} testid="proposal-diff" />
              <Button variant="stamp" onClick={() => result.definition && onAccept(result.definition)}>
                Accept into the editor
              </Button>
            </>
          ) : (
            <div className="err" role="alert">
              The draft is not a valid workflow{result.attempts > 1 ? ` after ${result.attempts} tries` : ""}, so it cannot be used:
              <ul>
                {result.problems.map((p, i) => (
                  <li key={i}>
                    {p.step ? `${p.step}: ` : ""}
                    {p.problem}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
