// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useId, useState, type FormEvent } from "react";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Dialog } from "@/components/Dialog";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { useToast } from "@/components/Toast";
import { api, ApiError, errorMessage } from "@/lib/api/client";
import type { ProjectTemplate, Stage } from "@/lib/api/board";
import { ROLES, roleLabel } from "@/lib/people";
import { gateLabel, KIND_LABEL, pid, STAGE_KINDS } from "@/lib/projects";
import { isTeam, useSession } from "@/lib/session/SessionProvider";
import { useCan } from "@/lib/session/useCan";
import { useProject } from "./ProjectShell";

function StageRow({
  stage,
  first,
  last,
  canEdit,
  team,
  onRename,
  onApprover,
  onMove,
  onRemove,
}: {
  stage: Stage;
  first: boolean;
  last: boolean;
  canEdit: boolean;
  team: boolean;
  onRename: (s: Stage, name: string) => Promise<void>;
  onApprover: (s: Stage, role: string) => Promise<void>;
  onMove: (s: Stage, dir: -1 | 1) => void;
  onRemove: (s: Stage) => void;
}) {
  const [name, setName] = useState(stage.name);
  const dirty = name.trim() !== stage.name && name.trim() !== "";
  return (
    <li data-testid="stage-row" data-kind={stage.kind}>
      <div>
        {canEdit ? (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (dirty) void onRename(stage, name.trim());
            }}
          >
            <Input aria-label={`Name of ${stage.name}`} value={name} maxLength={80} onChange={(e) => setName(e.target.value)} style={{ width: 220 }} />
            {dirty && (
              <Button type="submit" size="small" variant="primary">
                Rename
              </Button>
            )}
          </form>
        ) : (
          <b>{stage.name}</b>
        )}
        <span className="kind">
          {KIND_LABEL[stage.kind] ?? stage.kind}
          {stage.gate ? ` · ${gateLabel(stage.gate)}` : ""}
          {stage.task_count ? ` · ${stage.task_count} task${stage.task_count === 1 ? "" : "s"}` : ""}
        </span>
        {team && stage.gate && canEdit && (
          <label className="small muted" style={{ display: "block", marginTop: 6 }}>
            Approver{" "}
            <select value={stage.approver_role ?? ""} onChange={(e) => onApprover(stage, e.target.value)} aria-label={`Approver of ${stage.name}`}>
              {stage.approver_user_id && <option value="">{stage.approver_name ?? "A named person"}</option>}
              {ROLES.filter((r) => r !== "client").map((r) => (
                <option key={r} value={r}>
                  {roleLabel(r)}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {canEdit && (
        <span className="row">
          <Button size="small" variant="quiet" disabled={first} onClick={() => onMove(stage, -1)} aria-label={`Move ${stage.name} up`}>
            ↑
          </Button>
          <Button size="small" variant="quiet" disabled={last} onClick={() => onMove(stage, 1)} aria-label={`Move ${stage.name} down`}>
            ↓
          </Button>
          <Button size="small" variant="danger" onClick={() => onRemove(stage)}>
            Remove
          </Button>
        </span>
      )}
    </li>
  );
}

/** A project's own stages: rename (the kind stays), reorder, remove, add; save them as a house template. */
export function StagesEditor() {
  const { project, stages, reloadStages } = useProject();
  const { me } = useSession();
  const team = isTeam(me);
  const canEdit = useCan("stages.edit", project.id);
  const canTemplates = useCan("templates.manage", project.id);
  const say = useToast();
  const id = useId();
  const [kind, setKind] = useState<string>("generation");
  const [newName, setNewName] = useState("");
  const [removing, setRemoving] = useState<{ stage: Stage; message: string } | null>(null);
  const [moveTo, setMoveTo] = useState("");
  const [saving, setSaving] = useState(false);
  const [tplName, setTplName] = useState("");
  const base = `/projects/${pid(project.id)}/stages`;

  const run = async (what: () => Promise<unknown>, ok: string) => {
    try {
      await what();
      await reloadStages();
      say(ok);
    } catch (e) {
      say(e instanceof Error ? e.message : "That did not work.", { bad: true });
    }
  };

  const rename = (s: Stage, name: string) => run(() => api.patch(`${base}/${pid(s.id)}`, { name }), `Renamed to ${name}.`);
  const approver = (s: Stage, role: string) => run(() => api.patch(`${base}/${pid(s.id)}`, { approver_role: role || null }), "Approver changed.");

  const move = (s: Stage, dir: -1 | 1) => {
    if (!stages) return;
    const ids = stages.map((x) => x.id);
    const i = ids.indexOf(s.id);
    [ids[i], ids[i + dir]] = [ids[i + dir], ids[i]];
    void run(() => api.post(`${base}/reorder`, { stage_ids: ids }), "Order saved.");
  };

  const remove = async (s: Stage, to?: string) => {
    try {
      await api.del(`${base}/${pid(s.id)}${to ? `?move_tasks_to=${pid(to)}` : ""}`);
      setRemoving(null);
      await reloadStages();
      say(`${s.name} removed.`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setMoveTo(stages?.find((x) => x.id !== s.id)?.id ?? "");
        setRemoving({ stage: s, message: errorMessage(e.body, e.message) });
      } else say(e instanceof Error ? e.message : "Could not remove the stage.", { bad: true });
    }
  };

  const add = async (e: FormEvent) => {
    e.preventDefault();
    const name = newName.trim() || KIND_LABEL[kind] || kind;
    await run(() => api.post(base, { kind, name }), `${name} added.`);
    setNewName("");
  };

  const saveTemplate = async (e: FormEvent) => {
    e.preventDefault();
    if (!tplName.trim()) return;
    setSaving(true);
    try {
      const t = await api.post<ProjectTemplate>("/project-templates", { project_id: project.id, name: tplName.trim() });
      say(`Saved as “${t.name}”.`);
      setTplName("");
    } catch (err) {
      say(err instanceof Error ? err.message : "Could not save the template.", { bad: true });
    } finally {
      setSaving(false);
    }
  };

  if (!stages) return <div className="wide" aria-busy="true" />;

  return (
    <div className="wide">
      <h2 className="sec">Stages</h2>
      <p className="lede2">This project&rsquo;s own stages. Renaming keeps what a stage does; other projects are not affected.</p>
      <div className="two">
        <Card>
          <ol className="stages-edit" aria-label="Stages">
            {stages.map((s, i) => (
              <StageRow
                key={`${s.id}:${s.name}`}
                stage={s}
                first={i === 0}
                last={i === stages.length - 1}
                canEdit={canEdit}
                team={team}
                onRename={rename}
                onApprover={approver}
                onMove={move}
                onRemove={(st) => void remove(st)}
              />
            ))}
          </ol>
        </Card>
        <aside className="margin">
          {canEdit && (
            <section>
              <h4>Add a stage</h4>
              <form onSubmit={add} noValidate>
                <Field label="Kind" htmlFor={`${id}-kind`}>
                  <select id={`${id}-kind`} value={kind} onChange={(e) => setKind(e.target.value)}>
                    {STAGE_KINDS.map((k) => (
                      <option key={k} value={k}>
                        {KIND_LABEL[k]}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Name" htmlFor={`${id}-name`} hint="Leave empty to use the kind's name.">
                  <Input id={`${id}-name`} value={newName} maxLength={80} onChange={(e) => setNewName(e.target.value)} />
                </Field>
                <Button type="submit">Add stage</Button>
              </form>
            </section>
          )}
          {canTemplates && (
            <section>
              <h4>Save as a house template</h4>
              <p className="hint">Anyone in the workspace can then start a project with these stages.</p>
              <form onSubmit={saveTemplate} className="row" noValidate>
                <Input aria-label="Template name" value={tplName} maxLength={80} onChange={(e) => setTplName(e.target.value)} placeholder="Brand ad" style={{ width: 180 }} />
                <Button type="submit" busy={saving} disabled={!tplName.trim()}>
                  Save
                </Button>
              </form>
            </section>
          )}
        </aside>
      </div>

      <Dialog open={removing !== null} onClose={() => setRemoving(null)} title={`Remove ${removing?.stage.name ?? "stage"}`}>
        <p>{removing?.message}</p>
        <Field label="Move its tasks to" htmlFor={`${id}-moveto`}>
          <select id={`${id}-moveto`} value={moveTo} onChange={(e) => setMoveTo(e.target.value)}>
            {stages
              .filter((s) => s.id !== removing?.stage.id)
              .map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
          </select>
        </Field>
        <div className="dialog-actions">
          <Button variant="quiet" onClick={() => setRemoving(null)}>
            Keep the stage
          </Button>
          <Button variant="danger" onClick={() => removing && void remove(removing.stage, moveTo)} disabled={!moveTo}>
            Move tasks and remove
          </Button>
        </div>
      </Dialog>
    </div>
  );
}
