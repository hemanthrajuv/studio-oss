// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./board.css";
import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Input } from "@/components/Input";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api } from "@/lib/api/client";
import type { ProjectTemplate } from "@/lib/api/board";
import { gateLabel } from "@/lib/projects";
import { useCan } from "@/lib/session/useCan";

function HouseTemplate({ t, canManage, onChanged }: { t: ProjectTemplate; canManage: boolean; onChanged: () => Promise<void> }) {
  const say = useToast();
  const [name, setName] = useState(t.name);
  const save = async () => {
    try {
      await api.patch(`/project-templates/${encodeURIComponent(t.id)}`, { name: name.trim() });
      say("Template renamed.");
      await onChanged();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not rename.", { bad: true });
    }
  };
  const remove = async () => {
    try {
      await api.del(`/project-templates/${encodeURIComponent(t.id)}`);
      say(`${t.name} deleted. Projects made from it keep their stages.`);
      await onChanged();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not delete.", { bad: true });
    }
  };
  return (
    <li data-testid="template" data-builtin={t.builtin}>
      <div>
        {canManage && !t.builtin ? (
          <span className="row">
            <Input aria-label={`Name of ${t.name}`} value={name} onChange={(e) => setName(e.target.value)} style={{ width: 220 }} />
            {name.trim() && name.trim() !== t.name && (
              <Button size="small" variant="primary" onClick={save}>
                Rename
              </Button>
            )}
          </span>
        ) : (
          <b>{t.name}</b>
        )}
        <span className="kind">{t.builtin ? "built in" : "house"}</span>
        <p className="hint" style={{ margin: "6px 0 0" }}>
          {t.stages.map((s) => `${s.name}${s.gate ? ` (${gateLabel(s.gate)})` : ""}`).join(" → ")}
        </p>
      </div>
      {canManage && !t.builtin && (
        <Button size="small" variant="danger" onClick={remove}>
          Delete
        </Button>
      )}
    </li>
  );
}

/** Built-in templates (read only) and the workspace's own house templates. */
export function TemplatesPage() {
  const say = useToast();
  const canManage = useCan("templates.manage");
  const [list, setList] = useState<ProjectTemplate[] | null>(null);
  const load = useCallback(async () => {
    try {
      setList(await api.get<ProjectTemplate[]>("/project-templates"));
    } catch (e) {
      setList([]);
      say(e instanceof Error ? e.message : "Could not load templates.", { bad: true });
    }
  }, [say]);
  useEffect(() => {
    void load();
  }, [load]);

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">Project templates</h1>
        <p className="lede2">
          A template is the list of stages a new project starts with. Save a project&rsquo;s stages as a house template from its Stages page.
        </p>
        <Card>
          {list === null ? (
            <p className="muted">Loading…</p>
          ) : (
            <ul className="stages-edit">
              {list.map((t) => (
                <HouseTemplate key={`${t.id}:${t.name}`} t={t} canManage={canManage} onChanged={load} />
              ))}
            </ul>
          )}
        </Card>
      </div>
    </WorkspaceShell>
  );
}
