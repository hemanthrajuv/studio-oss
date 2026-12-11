// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useEffect, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { api, ApiError } from "@/lib/api/client";
import type { Invitation, Project } from "@/lib/api/types";
import { inviteUrl, ROLE_HINT, ROLE_LABEL, ROLES, type RoleName } from "@/lib/people";
import { useCan } from "@/lib/session/useCan";

export interface InviteDialogProps {
  open: boolean;
  onClose: () => void;
  /** Called with the new invitation once it exists (the workspace is now in team mode). */
  onCreated?: (inv: Invitation) => void;
  /** Preselect a project (e.g. from a project's members panel). */
  projectId?: string;
}

/** Invite by email or by link: a role, optionally one project, an expiry and (links) a number of uses. */
export function InviteDialog({ open, onClose, onCreated, projectId }: InviteDialogProps) {
  const id = useId();
  const canInviteOwners = useCan("members.manage_owners");
  const [kind, setKind] = useState<"link" | "email">("link");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<RoleName>("artist");
  const [project, setProject] = useState(projectId ?? "");
  const [days, setDays] = useState(7);
  const [uses, setUses] = useState(1);
  const [projects, setProjects] = useState<Project[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState<Invitation | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!open) return;
    setKind("link");
    setEmail("");
    setRole("artist");
    setProject(projectId ?? "");
    setDays(7);
    setUses(1);
    setError(null);
    setBusy(false);
    setCreated(null);
    setCopied(false);
    api.get<Project[]>("/projects").then(setProjects, () => setProjects([]));
  }, [open, projectId]);

  const roles = ROLES.filter((r) => r !== "owner" || canInviteOwners);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (kind === "email" && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) {
      setError("Enter the email address to invite.");
      return;
    }
    setBusy(true);
    try {
      const inv = await api.post<Invitation>("/invitations", {
        kind,
        email: kind === "email" ? email.trim() : null,
        role,
        project_id: project || null,
        expires_in_days: days,
        max_uses: kind === "email" ? 1 : uses,
      });
      setCreated(inv);
      onCreated?.(inv);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 403
          ? "You cannot invite someone with that role."
          : err instanceof Error
            ? err.message
            : "Could not create the invitation.",
      );
    } finally {
      setBusy(false);
    }
  };

  const link = created?.link ? inviteUrl(created.link) : null;

  const copy = async () => {
    if (!link) return;
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} title="Invite people">
      {created ? (
        <div data-testid="invite-created">
          <p>
            {created.kind === "email"
              ? `An invitation is on its way to ${created.email}. You can also send them this link yourself.`
              : `Anyone with this link can join as ${ROLE_LABEL[created.role as RoleName] ?? created.role}${
                  created.max_uses > 1 ? `, up to ${created.max_uses} people` : ""
                }.`}
          </p>
          {link && (
            <div className="linkbox">
              <Input readOnly aria-label="Invitation link" value={link} onFocus={(e) => e.currentTarget.select()} />
              <Button onClick={copy}>{copied ? "Copied" : "Copy link"}</Button>
            </div>
          )}
          <div className="dialog-actions">
            <Button variant="primary" onClick={onClose}>
              Done
            </Button>
          </div>
        </div>
      ) : (
        <form onSubmit={submit} noValidate>
          <div className="field">
            <span className="label">How</span>
            <div className="segs" role="radiogroup" aria-label="How">
              <label>
                <input type="radio" name="kind" checked={kind === "link"} onChange={() => setKind("link")} /> By link
              </label>
              <label>
                <input type="radio" name="kind" checked={kind === "email"} onChange={() => setKind("email")} /> By email
              </label>
            </div>
          </div>
          {kind === "email" && (
            <Field label="Email" htmlFor={`${id}-email`}>
              <Input id={`${id}-email`} type="email" autoFocus value={email} onChange={(e) => setEmail(e.target.value)} />
            </Field>
          )}
          <Field label="Role" htmlFor={`${id}-role`} hint={ROLE_HINT[role]}>
            <select id={`${id}-role`} value={role} onChange={(e) => setRole(e.target.value as RoleName)}>
              {roles.map((r) => (
                <option key={r} value={r}>
                  {ROLE_LABEL[r]}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Project" htmlFor={`${id}-project`} hint="Optional. With a project, the role applies there.">
            <select id={`${id}-project`} value={project} onChange={(e) => setProject(e.target.value)}>
              <option value="">Whole workspace</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title}
                </option>
              ))}
            </select>
          </Field>
          <div className="row" style={{ alignItems: "flex-start", gap: 16 }}>
            <Field label="Expires after (days)" htmlFor={`${id}-days`}>
              <Input
                id={`${id}-days`}
                type="number"
                min={1}
                max={90}
                value={days}
                onChange={(e) => setDays(Math.max(1, Math.min(90, Number(e.target.value) || 7)))}
              />
            </Field>
            {kind === "link" && (
              <Field label="Uses" htmlFor={`${id}-uses`}>
                <Input
                  id={`${id}-uses`}
                  type="number"
                  min={1}
                  max={100}
                  value={uses}
                  onChange={(e) => setUses(Math.max(1, Math.min(100, Number(e.target.value) || 1)))}
                />
              </Field>
            )}
          </div>
          {error && (
            <p className="err" role="alert">
              {error}
            </p>
          )}
          <div className="dialog-actions">
            <Button variant="quiet" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" busy={busy}>
              {kind === "email" ? "Send invitation" : "Create link"}
            </Button>
          </div>
        </form>
      )}
    </Dialog>
  );
}
