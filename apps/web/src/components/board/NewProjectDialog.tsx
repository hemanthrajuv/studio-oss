// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./board.css";
import { useRouter } from "next/navigation";
import { useEffect, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { api } from "@/lib/api/client";
import type { ProjectTemplate } from "@/lib/api/board";
import type { Project } from "@/lib/api/types";
import { isTeam, useSession } from "@/lib/session/SessionProvider";

function TemplatePicker({ templates, value, onChange }: { templates: ProjectTemplate[]; value: string; onChange: (id: string) => void }) {
  return (
    <fieldset className="tpl-list" aria-label="Template">
      {templates.map((t) => (
        <label key={t.id}>
          <input type="radio" name="template" value={t.id} checked={value === t.id} onChange={() => onChange(t.id)} />
          <span>
            {t.name}
            {!t.builtin && <span className="pill" style={{ marginLeft: 6 }}>house</span>}
          </span>
          <small>{t.description ?? t.stages.map((s) => s.name).join(" · ")}</small>
        </label>
      ))}
    </fieldset>
  );
}

/**
 * New project: a working title, and a template. A solo maker sees only the title (the short film
 * template is the default); the template list waits under "More options".
 */
export function NewProjectDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const router = useRouter();
  const { me } = useSession();
  const team = isTeam(me);
  const id = useId();
  const [title, setTitle] = useState("");
  const [templates, setTemplates] = useState<ProjectTemplate[]>([]);
  const [template, setTemplate] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setTitle("");
    setError(null);
    setBusy(false);
    api.get<ProjectTemplate[]>("/project-templates").then(
      (ts) => {
        setTemplates(ts);
        setTemplate((cur) => cur || ts[0]?.id || "");
      },
      () => setTemplates([]),
    );
  }, [open]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim()) {
      setError("Give it a working title.");
      return;
    }
    setBusy(true);
    try {
      const body: Record<string, unknown> = { title: title.trim() };
      if (template && template !== templates[0]?.id) body.template = template;
      const p = await api.post<Project>("/projects", body);
      router.push(`/p/${p.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the project.");
      setBusy(false);
    }
  };

  const picker = templates.length > 0 && <TemplatePicker templates={templates} value={template} onChange={setTemplate} />;

  return (
    <Dialog open={open} onClose={onClose} title="New project">
      <form onSubmit={submit} noValidate>
        <Field label="Working title" htmlFor={`${id}-title`} error={error}>
          <Input id={`${id}-title`} autoFocus value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
        </Field>
        {picker &&
          (team ? (
            <div className="field">
              <span className="label">Template</span>
              {picker}
            </div>
          ) : (
            <details className="more-options">
              <summary>More options</summary>
              {picker}
            </details>
          ))}
        <div className="dialog-actions">
          <Button variant="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" busy={busy}>
            Create project
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
