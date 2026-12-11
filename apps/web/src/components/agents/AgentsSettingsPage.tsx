// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./agents.css";
import Link from "next/link";
import { useCallback, useEffect, useId, useMemo, useState, type FormEvent } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Dialog } from "@/components/Dialog";
import { EmptyState } from "@/components/EmptyState";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import {
  DECISION_LABEL,
  DECISIONS,
  decisionTone,
  SCOPE_LABEL,
  type AgentCall,
  type AgentLimits,
  type AgentSettings,
  type AgentsOverview,
  type AgentSwitch,
} from "@/lib/api/agents";
import { api, ApiError } from "@/lib/api/client";
import type { Member } from "@/lib/api/types";
import { isTeam, useSession } from "@/lib/session/SessionProvider";
import { useCan, usePermissions } from "@/lib/session/useCan";
import { refreshPauseState } from "./AgentsPausedBanner";

/**
 * Settings → Agents & security: a switch per agent group and Pause all, limits, research domains (owner),
 * and the audit log with filters, decision chips, trace links and CSV export (owner and producer).
 */
export function AgentsSettingsPage() {
  const { me } = useSession();
  const perms = usePermissions();
  const canManage = useCan("agents.manage");
  const canAudit = perms?.has("agents.audit.view") ?? false;
  const say = useToast();
  const [o, setO] = useState<AgentsOverview | null>(null);
  const [confirm, setConfirm] = useState<AgentSwitch | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [auditEpoch, setAuditEpoch] = useState(0);

  const load = useCallback(async () => {
    try {
      const r = await api.get<AgentsOverview>("/agents");
      setO(r);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load agents.", { bad: true });
    }
  }, [say]);

  useEffect(() => {
    if (canAudit) void load();
  }, [canAudit, load]);

  const flip = async (s: AgentSwitch, paused: boolean) => {
    setBusy(s.agent);
    try {
      await api.put(`/agents/switches/${encodeURIComponent(s.agent)}`, { paused, note: "" });
      await load();
      refreshPauseState();
      setAuditEpoch((n) => n + 1);
      say(paused ? `${s.label} paused.` : `${s.label} resumed.`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not change the switch.", { bad: true });
    } finally {
      setBusy(null);
      setConfirm(null);
    }
  };

  if (perms === null) {
    return (
      <WorkspaceShell>
        <div className="wide">
          <p className="muted">Loading…</p>
        </div>
      </WorkspaceShell>
    );
  }

  if (!canAudit) {
    return (
      <WorkspaceShell>
        <div className="wide">
          <h1 className="big">Agents &amp; security</h1>
          <EmptyState action={<Link className="btn" href="/settings">Settings</Link>}>
            Only the workspace owner and producers see the agents, their limits and the audit log.
          </EmptyState>
        </div>
      </WorkspaceShell>
    );
  }

  const groupOf = (name: string) => (o?.policies ?? []).filter((p) => p.group === name).map((p) => p.name);
  const all = o?.switches.find((s) => s.agent === "*");

  return (
    <WorkspaceShell>
      <div className="wide">
        <p className="small muted">
          <Link href="/settings">Settings</Link>
        </p>
        <h1 className="big">Agents &amp; security</h1>
        <p className="lede2">
          What the assistants in Studio may do, how fast and how much they may spend, which sites research may read, and
          everything they did. Pausing stops an agent before its next model or tool call; nothing else in Studio stops.
        </p>
        <div className="two">
          <div>
            <Card title="Switches" meta={canManage ? undefined : "owner only"} data-testid="agent-switches">
              {!o ? (
                <p className="muted">Loading…</p>
              ) : (
                <div className="table-wrap">
                  <table className="ledger">
                    <tbody>
                      {o.switches.map((s) => {
                        const instance = s.paused_by === "instance";
                        const members = s.agent === "*" ? [] : groupOf(s.agent);
                        return (
                          <tr key={s.agent} data-switch={s.agent}>
                            <td>
                              <b>{s.label}</b>
                              <div className="small muted">
                                {s.agent === "*" ? "Every agent in the workspace" : members.join(", ") || "No agents yet"}
                              </div>
                            </td>
                            <td>
                              {s.paused ? (
                                <Badge tone="flag">{instance ? "paused by the operator" : "paused"}</Badge>
                              ) : (
                                <Badge tone="stamp">running</Badge>
                              )}
                            </td>
                            <td className="actions">
                              {canManage && !instance && (
                                <label className="ag-switch">
                                  <input
                                    type="checkbox"
                                    role="switch"
                                    aria-label={`${s.label} running`}
                                    checked={!s.paused}
                                    disabled={busy !== null || (s.agent !== "*" && Boolean(all?.paused))}
                                    onChange={(e) => {
                                      const pause = !e.target.checked;
                                      if (pause && s.agent === "*") setConfirm(s);
                                      else void flip(s, pause);
                                    }}
                                  />
                                  {s.paused ? "Resume" : "Pause"}
                                </label>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
            <AuditLog epoch={auditEpoch} agents={o} team={isTeam(me)} />
          </div>
          <aside className="margin">
            {o && <Limits limits={o.limits} policies={o.policies.map((p) => p.name)} canManage={canManage} onSaved={(l) => setO({ ...o, limits: l })} />}
            {canManage && <ResearchDomains />}
            <section>
              <h4>Records</h4>
              <p className="hint">
                The audit log is append-only: nobody can edit or delete a record. Arguments are stored with secrets removed.
              </p>
            </section>
          </aside>
        </div>
      </div>
      <Dialog open={confirm !== null} onClose={() => setConfirm(null)} title="Pause all agents?">
        <p>
          The copilot, MCP clients, research, writing jobs, automatic checks and judges, and workflows stop before their next
          model or tool call. Running agent jobs fail with “agents paused”. Boards, uploads, reviews and other features keep
          working.
        </p>
        <div className="dialog-actions">
          <Button variant="quiet" onClick={() => setConfirm(null)}>
            Cancel
          </Button>
          <Button variant="danger" busy={busy === "*"} onClick={() => confirm && void flip(confirm, true)}>
            Pause all agents
          </Button>
        </div>
      </Dialog>
    </WorkspaceShell>
  );
}

// ------------------------------------------------------------------ limits

function Limits({
  limits,
  policies,
  canManage,
  onSaved,
}: {
  limits: AgentLimits;
  policies: string[];
  canManage: boolean;
  onSaved: (l: AgentLimits) => void;
}) {
  const id = useId();
  const say = useToast();
  const [scope, setScope] = useState<"token" | "copilot_user" | "agent">("agent");
  const [ref, setRef] = useState("");
  const [calls, setCalls] = useState("");
  const [spend, setSpend] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const edit = (r: AgentLimits["rows"][number]) => {
    setScope(r.scope);
    setRef(r.ref);
    setCalls(r.calls_per_minute == null ? "" : String(r.calls_per_minute));
    setSpend(r.spend_usd_per_day == null ? "" : String(r.spend_usd_per_day));
  };

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const l = await api.put<AgentLimits>("/agents/limits", {
        scope,
        ref: ref.trim(),
        calls_per_minute: calls.trim() === "" ? null : Number(calls),
        spend_usd_per_day: spend.trim() === "" ? null : spend.trim(),
      });
      onSaved(l);
      say(calls.trim() === "" && spend.trim() === "" ? "Limit removed: the default applies." : "Limit saved.");
      setRef("");
      setCalls("");
      setSpend("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the limit.");
    } finally {
      setBusy(false);
    }
  };

  const v = (x: unknown, unit: string) => (x == null ? "no limit" : `${x} ${unit}`);

  return (
    <section data-testid="agent-limits">
      <h4>Limits</h4>
      <table className="ledger small">
        <thead>
          <tr>
            <th>Applies to</th>
            <th className="num">Calls / min</th>
            <th className="num">USD / day</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(limits.defaults).map(([s, d]) => (
            <tr key={s}>
              <td>
                {SCOPE_LABEL[s] ?? s} <span className="muted">default</span>
              </td>
              <td className="num">{v(d.calls_per_minute, "")}</td>
              <td className="num">{v(d.spend_usd_per_day, "")}</td>
            </tr>
          ))}
          {limits.rows.map((r) => (
            <tr key={`${r.scope}:${r.ref}`} data-limit={`${r.scope}:${r.ref}`}>
              <td>
                {SCOPE_LABEL[r.scope]} <span className="mono small">{r.ref.length > 12 ? `${r.ref.slice(0, 8)}…` : r.ref}</span>
                {canManage && (
                  <Button size="small" variant="quiet" onClick={() => edit(r)} aria-label={`Edit limit ${r.ref}`}>
                    Edit
                  </Button>
                )}
              </td>
              <td className="num">{v(r.calls_per_minute, "")}</td>
              <td className="num">{v(r.spend_usd_per_day, "")}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {canManage && (
        <form onSubmit={save} noValidate style={{ marginTop: 12 }}>
          <Field label="Limit for" htmlFor={`${id}-scope`}>
            <select id={`${id}-scope`} value={scope} onChange={(e) => setScope(e.target.value as typeof scope)}>
              <option value="agent">A job agent</option>
              <option value="token">An MCP token</option>
              <option value="copilot_user">A person’s copilot</option>
            </select>
          </Field>
          {scope === "agent" ? (
            <Field label="Agent" htmlFor={`${id}-ref`}>
              <select id={`${id}-ref`} value={ref} onChange={(e) => setRef(e.target.value)}>
                <option value="">Choose…</option>
                {policies.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </Field>
          ) : (
            <Field label={scope === "token" ? "Token id" : "Person’s id"} htmlFor={`${id}-ref`}>
              <Input id={`${id}-ref`} value={ref} onChange={(e) => setRef(e.target.value)} className="input mono" />
            </Field>
          )}
          <div className="row">
            <Field label="Calls per minute" htmlFor={`${id}-calls`}>
              <Input id={`${id}-calls`} inputMode="numeric" value={calls} onChange={(e) => setCalls(e.target.value)} />
            </Field>
            <Field label="USD per day" htmlFor={`${id}-spend`} error={error}>
              <Input id={`${id}-spend`} inputMode="decimal" value={spend} onChange={(e) => setSpend(e.target.value)} />
            </Field>
          </div>
          <p className="hint">Leave both empty to go back to the default.</p>
          <Button type="submit" busy={busy} disabled={!ref.trim()}>
            Save limit
          </Button>
        </form>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ research domains

function ResearchDomains() {
  const id = useId();
  const say = useToast();
  const [s, setS] = useState<AgentSettings | null>(null);
  const [add, setAdd] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.get<AgentSettings>("/agents/settings").then(setS, (e) => setError(e instanceof Error ? e.message : "Could not load."));
  }, []);

  const put = async (domains: string[]) => {
    setBusy(true);
    setError(null);
    try {
      setS(await api.put<AgentSettings>("/agents/settings", { research_domains: domains }));
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save.");
      return false;
    } finally {
      setBusy(false);
    }
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!s || !add.trim()) return;
    if (await put([...s.research_domains, add.trim()])) {
      say(`Research may now read ${add.trim()}.`);
      setAdd("");
    }
  };

  return (
    <section data-testid="research-domains">
      <h4>Research domains</h4>
      <p className="hint">Research reads web pages only from these sites. Image fetches by link are not limited to them.</p>
      {s && (
        <>
          {s.instance_domains.length > 0 && (
            <>
              <p className="hint">For the whole instance (set by the operator):</p>
              <ul className="ag-domains">
                {s.instance_domains.map((d) => (
                  <li key={d}>
                    <span className="pill">{d}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
          <p className="hint">{s.research_domains.length ? "Added for this workspace:" : "No sites added for this workspace."}</p>
          <ul className="ag-domains">
            {s.research_domains.map((d) => (
              <li key={d}>
                <span className="pill">
                  {d}{" "}
                  <button
                    type="button"
                    className="btn quiet small"
                    aria-label={`Remove ${d}`}
                    disabled={busy}
                    onClick={() => void put(s.research_domains.filter((x) => x !== d))}
                  >
                    ×
                  </button>
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      <form onSubmit={submit} noValidate>
        <Field label="Add a site" htmlFor={`${id}-d`} error={error}>
          <Input id={`${id}-d`} value={add} placeholder="commons.wikimedia.org" onChange={(e) => setAdd(e.target.value)} />
        </Field>
        <Button type="submit" busy={busy} disabled={!add.trim() || !s}>
          Add
        </Button>
      </form>
    </section>
  );
}

// ------------------------------------------------------------------ audit log

function AuditLog({ epoch, agents, team }: { epoch: number; agents: AgentsOverview | null; team: boolean }) {
  const id = useId();
  const [agent, setAgent] = useState("");
  const [user, setUser] = useState("");
  const [token, setToken] = useState("");
  const [decision, setDecision] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [rows, setRows] = useState<AgentCall[] | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (team) api.get<Member[]>("/members").then(setMembers, () => setMembers([]));
  }, [team]);

  const query = useMemo(() => {
    const sp = new URLSearchParams();
    if (agent) sp.set("agent", agent);
    if (user) sp.set("user", user);
    if (/^[0-9a-f-]{36}$/i.test(token.trim())) sp.set("token", token.trim());
    if (decision) sp.set("decision", decision);
    if (from) sp.set("from", new Date(`${from}T00:00:00`).toISOString());
    if (to) sp.set("to", new Date(new Date(`${to}T00:00:00`).getTime() + 86_400_000).toISOString());
    return sp.toString();
  }, [agent, user, token, decision, from, to]);

  useEffect(() => {
    let live = true;
    setError(null);
    api.get<AgentCall[]>(`/agents/calls${query ? `?${query}` : ""}`).then(
      (r) => live && setRows(r),
      (e) => live && setError(e instanceof ApiError ? e.message : "Could not load the audit log."),
    );
    return () => {
      live = false;
    };
  }, [query, epoch]);

  const who = (uid: string | null | undefined) => (uid ? (members.find((m) => m.user_id === uid)?.name ?? `${uid.slice(0, 8)}…`) : "—");
  const names = [...new Set(["*", ...(agents?.switches.map((s) => s.agent) ?? []), ...(agents?.policies.map((p) => p.name) ?? [])])];

  return (
    <Card title="Audit log" meta={rows ? `${rows.length}${rows.length >= 100 ? "+" : ""} record${rows.length === 1 ? "" : "s"}` : undefined} style={{ marginTop: 18 }} data-testid="audit-log">
      <div className="ag-filters">
        <Field label="Agent" htmlFor={`${id}-agent`}>
          <select id={`${id}-agent`} value={agent} onChange={(e) => setAgent(e.target.value)}>
            <option value="">Any</option>
            {names.map((n) => (
              <option key={n} value={n}>
                {n === "*" ? "all agents (switch)" : n}
              </option>
            ))}
          </select>
        </Field>
        {team && (
          <Field label="Person" htmlFor={`${id}-user`}>
            <select id={`${id}-user`} value={user} onChange={(e) => setUser(e.target.value)}>
              <option value="">Anyone</option>
              {members.map((m) => (
                <option key={m.user_id} value={m.user_id}>
                  {m.name}
                </option>
              ))}
            </select>
          </Field>
        )}
        <Field label="Token" htmlFor={`${id}-token`}>
          <Input id={`${id}-token`} value={token} placeholder="token id" onChange={(e) => setToken(e.target.value)} className="input mono" />
        </Field>
        <Field label="Decision" htmlFor={`${id}-decision`}>
          <select id={`${id}-decision`} value={decision} onChange={(e) => setDecision(e.target.value)}>
            <option value="">Any</option>
            {DECISIONS.map((d) => (
              <option key={d} value={d}>
                {DECISION_LABEL[d]}
              </option>
            ))}
          </select>
        </Field>
        <Field label="From" htmlFor={`${id}-from`}>
          <Input id={`${id}-from`} type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
        </Field>
        <Field label="To" htmlFor={`${id}-to`}>
          <Input id={`${id}-to`} type="date" value={to} onChange={(e) => setTo(e.target.value)} />
        </Field>
        <a className="btn" href={`/api/agents/calls.csv${query ? `?${query}` : ""}`} download="agent-calls.csv">
          Export CSV
        </a>
      </div>
      {error && <p className="err">{error}</p>}
      {!rows ? (
        <p className="muted">Loading…</p>
      ) : rows.length === 0 ? (
        <p className="muted">No agent actions match.</p>
      ) : (
        <div className="table-wrap">
          <table className="ledger small">
            <thead>
              <tr>
                <th>When</th>
                <th>Agent</th>
                <th>Who</th>
                <th>Tool</th>
                <th>Decision</th>
                <th>Reason</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} data-call={r.id} data-decision={r.decision}>
                  <td className="mono">{new Date(r.at).toLocaleString()}</td>
                  <td>
                    {r.agent === "*" ? "all agents" : r.agent}
                    <div className="muted">{r.via}</div>
                  </td>
                  <td>
                    {who(r.user_id)}
                    {r.token_id && <div className="mono muted">token {r.token_id.slice(0, 8)}…</div>}
                  </td>
                  <td>
                    {r.tool ?? "—"}
                    {Object.keys(r.args ?? {}).length > 0 && <div className="ag-args">{JSON.stringify(r.args)}</div>}
                  </td>
                  <td>
                    <Badge tone={decisionTone(r.decision)}>{DECISION_LABEL[r.decision] ?? r.decision}</Badge>
                  </td>
                  <td>{r.reason ?? ""}</td>
                  <td>{r.trace_id && <Link href={`/traces/${encodeURIComponent(r.trace_id)}`}>Trace</Link>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
