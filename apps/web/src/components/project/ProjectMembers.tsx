// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useCallback, useEffect, useId, useState } from "react";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { Field } from "@/components/Field";
import { useToast } from "@/components/Toast";
import { api } from "@/lib/api/client";
import type { Asset, Member, ProjectMember, Share } from "@/lib/api/types";
import { ROLE_LABEL, ROLES, roleLabel, type RoleName } from "@/lib/people";
import { useSession } from "@/lib/session/SessionProvider";
import { forgetPermissions, useCan } from "@/lib/session/useCan";

/**
 * Project settings margin: who holds a role on this project, and (for clients) which items are
 * shared with them. Only shown to people who may manage members; shares need shares.manage.
 */
export function ProjectMembers({ projectId, assets: given }: { projectId: string; assets?: Asset[] | null }) {
  const { me, reload } = useSession();
  const say = useToast();
  const id = useId();
  const canManage = useCan("members.manage", projectId);
  const canShare = useCan("shares.manage", projectId);
  const pid = encodeURIComponent(projectId);
  const [rows, setRows] = useState<ProjectMember[] | null>(null);
  const [workspace, setWorkspace] = useState<Member[]>([]);
  const [shares, setShares] = useState<Share[]>([]);
  const [adding, setAdding] = useState("");
  const [role, setRole] = useState<RoleName>("client");
  const [busy, setBusy] = useState(false);
  const [sharingWith, setSharingWith] = useState<ProjectMember | null>(null);
  const [loaded, setLoaded] = useState<Asset[] | null>(null);
  const assets = given ?? loaded;

  const load = useCallback(async () => {
    const [pm, wm] = await Promise.all([
      api.get<ProjectMember[]>(`/projects/${pid}/members`),
      api.get<Member[]>("/members").catch(() => [] as Member[]),
    ]);
    setRows(pm);
    setWorkspace(wm);
  }, [pid]);

  const loadShares = useCallback(async () => {
    setShares(await api.get<Share[]>(`/projects/${pid}/shares`).catch(() => [] as Share[]));
  }, [pid]);

  useEffect(() => {
    if (!canManage) return;
    load().catch((e) => say(e instanceof Error ? e.message : "Could not load project members.", { bad: true }));
  }, [canManage, load, say]);

  useEffect(() => {
    if (canShare) void loadShares();
  }, [canShare, loadShares]);

  // The items a client can be given; only assets are shareable in this change.
  useEffect(() => {
    if (given !== undefined || !canShare) return;
    api.get<Asset[]>(`/projects/${pid}/assets`).then(setLoaded, () => setLoaded([]));
  }, [given, canShare, pid]);

  if (!canManage) return null;

  const onProject = new Set((rows ?? []).map((r) => r.user_id));
  const candidates = workspace.filter((m) => !onProject.has(m.user_id) && m.role !== "owner");
  const assetName = (itemId: string) => assets?.find((a) => a.id === itemId)?.filename ?? itemId.slice(0, 8);

  const add = async () => {
    if (!adding) return;
    setBusy(true);
    try {
      await api.post(`/projects/${pid}/members`, { user_id: adding, role });
      setAdding("");
      await load();
      say("Added to the project.");
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not add them.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const changeRole = async (r: ProjectMember, next: string) => {
    try {
      await api.patch(`/projects/${pid}/members/${encodeURIComponent(r.user_id)}`, { role: next });
      if (r.user_id === me.user.id) {
        forgetPermissions();
        await reload();
      }
      await load();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not change the role.", { bad: true });
    }
  };

  const remove = async (r: ProjectMember) => {
    try {
      await api.del(`/projects/${pid}/members/${encodeURIComponent(r.user_id)}`);
      await Promise.all([load(), loadShares()]);
      say(`${r.name} was taken off the project.`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not remove them.", { bad: true });
    }
  };

  const revoke = async (s: Share) => {
    try {
      await api.post(`/shares/${encodeURIComponent(s.id)}/revoke`);
      await loadShares();
      say("Share revoked.");
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not revoke.", { bad: true });
    }
  };

  return (
    <section data-testid="project-members">
      <h4>Members</h4>
      <p className="hint">A role here replaces the person&apos;s workspace role on this project. Clients see only what you share.</p>
      {rows === null ? (
        <p className="muted small">Loading…</p>
      ) : rows.length === 0 ? (
        <p className="muted small">Everyone on the team works here with their workspace role.</p>
      ) : (
        <ul className="notes">
          {rows.map((r) => {
            const mine = shares.filter((s) => s.user_id === r.user_id && !s.revoked_at);
            return (
              <li key={r.user_id} data-project-member={r.email}>
                {r.name}
                <small>
                  <select
                    aria-label={`Project role of ${r.name}`}
                    value={r.role}
                    onChange={(e) => changeRole(r, e.target.value)}
                    style={{ marginRight: 8 }}
                  >
                    {ROLES.filter((x) => x !== "owner").map((x) => (
                      <option key={x} value={x}>
                        {ROLE_LABEL[x]}
                      </option>
                    ))}
                  </select>
                  <Button size="small" variant="quiet" onClick={() => remove(r)}>
                    Take off
                  </Button>
                </small>
                {r.role === "client" && canShare && (
                  <small>
                    {mine.length === 0 ? (
                      "Nothing shared yet. "
                    ) : (
                      <span data-testid="shares">
                        {mine.map((s) => (
                          <span key={s.id} className="row" style={{ gap: 4 }}>
                            Shared: {assetName(s.item_id)}
                            <Button size="small" variant="quiet" onClick={() => revoke(s)} aria-label={`Revoke ${assetName(s.item_id)}`}>
                              Revoke
                            </Button>
                          </span>
                        ))}
                      </span>
                    )}
                    <Button size="small" variant="quiet" onClick={() => setSharingWith(r)}>
                      Share items…
                    </Button>
                  </small>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {candidates.length > 0 && (
        <div className="row" style={{ marginTop: 10 }}>
          <label className="sr-only" htmlFor={`${id}-who`}>
            Person to add
          </label>
          <select id={`${id}-who`} value={adding} onChange={(e) => setAdding(e.target.value)}>
            <option value="">Add someone…</option>
            {candidates.map((m) => (
              <option key={m.user_id} value={m.user_id}>
                {m.name} ({roleLabel(m.role).toLowerCase()})
              </option>
            ))}
          </select>
          <label className="sr-only" htmlFor={`${id}-role`}>
            Project role
          </label>
          <select id={`${id}-role`} value={role} onChange={(e) => setRole(e.target.value as RoleName)}>
            {ROLES.filter((x) => x !== "owner").map((x) => (
              <option key={x} value={x}>
                {ROLE_LABEL[x]}
              </option>
            ))}
          </select>
          <Button size="small" onClick={add} busy={busy} disabled={!adding}>
            Add
          </Button>
        </div>
      )}
      <ShareDialog
        projectId={projectId}
        member={sharingWith}
        assets={assets ?? []}
        already={new Set(shares.filter((s) => sharingWith && s.user_id === sharingWith.user_id && !s.revoked_at).map((s) => s.item_id))}
        onClose={() => setSharingWith(null)}
        onShared={() => void loadShares()}
      />
    </section>
  );
}

function ShareDialog({
  projectId,
  member,
  assets,
  already,
  onClose,
  onShared,
}: {
  projectId: string;
  member: ProjectMember | null;
  assets: Asset[];
  already: Set<string>;
  onClose: () => void;
  onShared: () => void;
}) {
  const say = useToast();
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const open = member !== null;

  useEffect(() => {
    if (open) setPicked(new Set());
  }, [open]);

  const submit = async () => {
    if (!member || picked.size === 0) return;
    setBusy(true);
    try {
      await api.post(`/projects/${encodeURIComponent(projectId)}/shares`, {
        user_id: member.user_id,
        items: [...picked].map((item_id) => ({ item_type: "asset", item_id })),
      });
      say(`Shared ${picked.size} item${picked.size === 1 ? "" : "s"} with ${member.name}.`);
      onShared();
      onClose();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not share.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const available = assets.filter((a) => !already.has(a.id));

  return (
    <Dialog open={open} onClose={onClose} title={member ? `Share with ${member.name}` : "Share"}>
      {available.length === 0 ? (
        <p className="muted">Everything in this project is already shared with them, or there is nothing to share yet.</p>
      ) : (
        <Field label="Assets" htmlFor="share-assets">
          <div id="share-assets" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {available.map((a) => (
              <label key={a.id} className="row">
                <input
                  type="checkbox"
                  checked={picked.has(a.id)}
                  onChange={(e) =>
                    setPicked((s) => {
                      const n = new Set(s);
                      if (e.target.checked) n.add(a.id);
                      else n.delete(a.id);
                      return n;
                    })
                  }
                />
                {a.filename}
              </label>
            ))}
          </div>
        </Field>
      )}
      <div className="dialog-actions">
        <Button variant="quiet" onClick={onClose}>
          Cancel
        </Button>
        <Button variant="primary" onClick={submit} busy={busy} disabled={picked.size === 0}>
          Share
        </Button>
      </div>
    </Dialog>
  );
}
