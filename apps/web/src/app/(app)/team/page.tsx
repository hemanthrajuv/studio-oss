// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { InviteDialog } from "@/components/people/InviteDialog";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import type { Invitation, Member } from "@/lib/api/types";
import { initials, inviteUrl, ROLE_LABEL, ROLES, roleLabel, shortDate } from "@/lib/people";
import { useSession } from "@/lib/session/SessionProvider";
import { forgetPermissions, useCan } from "@/lib/session/useCan";

function pending(inv: Invitation): boolean {
  return inv.state === "pending";
}

export default function TeamPage() {
  const { me, reload } = useSession();
  const say = useToast();
  const canView = useCan("members.view");
  const canManage = useCan("members.manage");
  const canOwners = useCan("members.manage_owners");
  const [members, setMembers] = useState<Member[] | null>(null);
  const [invites, setInvites] = useState<Invitation[] | null>(null);
  const [inviting, setInviting] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const org = me.orgs.find((o) => o.id === me.active_org_id) ?? me.orgs[0];

  const load = useCallback(async () => {
    try {
      setMembers(await api.get<Member[]>("/members"));
    } catch (e) {
      setMembers([]);
      if (!(e instanceof ApiError && e.status === 403)) say(e instanceof Error ? e.message : "Could not load members.", { bad: true });
    }
  }, [say]);

  const loadInvites = useCallback(async () => {
    try {
      setInvites(await api.get<Invitation[]>("/invitations"));
    } catch {
      setInvites([]);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, me.active_org_id]);

  useEffect(() => {
    if (canManage) void loadInvites();
  }, [canManage, loadInvites, me.active_org_id]);

  const changeRole = async (m: Member, role: string) => {
    setBusy(m.user_id);
    try {
      await api.patch(`/members/${encodeURIComponent(m.user_id)}`, { role });
      say(`${m.name} is now ${roleLabel(role).toLowerCase()}.`);
      if (m.user_id === me.user.id) {
        forgetPermissions();
        await reload();
      }
      await load();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not change the role.", { bad: true });
      await load();
    } finally {
      setBusy(null);
    }
  };

  const remove = async (m: Member) => {
    const self = m.user_id === me.user.id;
    if (!window.confirm(self ? "Leave this workspace?" : `Remove ${m.name} from this workspace? Their work stays.`)) return;
    setBusy(m.user_id);
    try {
      await api.del(`/members/${encodeURIComponent(m.user_id)}`);
      say(self ? "You left the workspace." : `${m.name} was removed.`);
      if (self) {
        forgetPermissions();
        await reload();
        return;
      }
      await Promise.all([load(), reload()]);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not remove them.", { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const revoke = async (inv: Invitation) => {
    setBusy(inv.id);
    try {
      await api.post(`/invitations/${encodeURIComponent(inv.id)}/revoke`);
      say("Invitation revoked.");
      await Promise.all([loadInvites(), reload()]);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not revoke.", { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const copy = async (inv: Invitation) => {
    if (!inv.link) return;
    try {
      await navigator.clipboard.writeText(inviteUrl(inv.link));
      say("Link copied.");
    } catch {
      say(inviteUrl(inv.link));
    }
  };

  const open = (invites ?? []).filter(pending);

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">Team</h1>
        <p className="lede2">Who works in {org?.name ?? "this workspace"}, and what each of them can do.</p>
        <div className="two">
          <div style={{ display: "flex", flexDirection: "column", gap: 28 }}>
            <Card
              title={org?.name ?? "Workspace"}
              meta={
                canManage ? (
                  <Button size="small" variant="primary" onClick={() => setInviting(true)}>
                    Invite
                  </Button>
                ) : (
                  "members"
                )
              }
            >
              {members === null ? (
                <p className="muted" aria-busy="true">
                  Loading…
                </p>
              ) : !canView && members.length === 0 ? (
                <EmptyState>Only the team can see who is in this workspace.</EmptyState>
              ) : (
                <div className="table-wrap">
                  <table className="ledger" data-testid="members">
                    <thead>
                      <tr>
                        <th>Name</th>
                        <th>Role</th>
                        <th>Projects</th>
                        <th>Joined</th>
                        {canManage && <th className="actions"><span className="sr-only">Actions</span></th>}
                      </tr>
                    </thead>
                    <tbody>
                      {members.map((m) => {
                        const ownerLocked = m.role === "owner" && !canOwners;
                        return (
                          <tr key={m.user_id} data-member={m.email}>
                            <td>
                              <div className="who-cell">
                                <span className="av" aria-hidden="true">
                                  {initials(m.name)}
                                </span>
                                <span>
                                  {m.name}
                                  {m.user_id === me.user.id && <span className="muted"> (you)</span>}
                                  <small>{m.email}</small>
                                </span>
                              </div>
                            </td>
                            <td>
                              {canManage && !ownerLocked ? (
                                <select
                                  aria-label={`Role of ${m.name}`}
                                  value={m.role}
                                  disabled={busy === m.user_id}
                                  onChange={(e) => changeRole(m, e.target.value)}
                                >
                                  {ROLES.filter((r) => r !== "owner" || canOwners).map((r) => (
                                    <option key={r} value={r}>
                                      {ROLE_LABEL[r]}
                                    </option>
                                  ))}
                                </select>
                              ) : (
                                <span data-testid="role">{roleLabel(m.role)}</span>
                              )}
                            </td>
                            <td className="small muted">
                              {m.projects?.length
                                ? m.projects.map((p) => `${p.title} (${roleLabel(p.role).toLowerCase()})`).join(", ")
                                : m.role === "client"
                                  ? "None yet"
                                  : "All"}
                            </td>
                            <td className="small muted">{shortDate(m.joined_at)}</td>
                            {canManage && (
                              <td className="actions">
                                {!ownerLocked && (
                                  <Button size="small" variant="quiet" disabled={busy === m.user_id} onClick={() => remove(m)}>
                                    {m.user_id === me.user.id ? "Leave" : "Remove"}
                                  </Button>
                                )}
                              </td>
                            )}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>

            {canManage && (
              <Card title="Pending invitations" meta={invites ? `${open.length}` : ""}>
                {invites === null ? (
                  <p className="muted">Loading…</p>
                ) : open.length === 0 ? (
                  <p className="muted small" style={{ margin: 0 }}>
                    No invitations waiting.
                  </p>
                ) : (
                  <div className="table-wrap">
                    <table className="ledger" data-testid="invitations">
                      <thead>
                        <tr>
                          <th>For</th>
                          <th>Role</th>
                          <th>Uses</th>
                          <th>Expires</th>
                          <th className="actions"><span className="sr-only">Actions</span></th>
                        </tr>
                      </thead>
                      <tbody>
                        {open.map((inv) => (
                          <tr key={inv.id}>
                            <td>{inv.kind === "email" ? inv.email : <Badge>Link</Badge>}</td>
                            <td>{roleLabel(inv.role)}</td>
                            <td className="small muted">
                              {inv.uses} of {inv.max_uses}
                            </td>
                            <td className="small muted">{shortDate(inv.expires_at)}</td>
                            <td className="actions">
                              {inv.link && (
                                <Button size="small" variant="quiet" onClick={() => copy(inv)}>
                                  Copy link
                                </Button>
                              )}
                              <Button size="small" variant="quiet" disabled={busy === inv.id} onClick={() => revoke(inv)}>
                                Revoke
                              </Button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </Card>
            )}
          </div>
          <aside className="margin">
            <section>
              <h4>Roles</h4>
              <p className="hint">
                One role per person for the whole workspace, and optionally a different one on a single project (set it
                in the project&apos;s Members panel). Clients see only what is shared with them.
              </p>
            </section>
            <section>
              <h4>Removing someone</h4>
              <p className="hint">Their access ends on their next click. Everything they made stays, with their name on it.</p>
            </section>
          </aside>
        </div>
      </div>
      <InviteDialog
        open={inviting}
        onClose={() => setInviting(false)}
        onCreated={() => {
          void loadInvites();
          void reload();
        }}
      />
    </WorkspaceShell>
  );
}
