// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// copilot-and-mcp 7.1: Settings → Connect Claude. API by cm1: GET/POST /tokens, POST /tokens/{id}/revoke
// (owners: ?all=true and any token), GET /agent/calls?token_id= for "Test connection". A token's value comes back
// only in the create response; the page shows it in the reveal dialog and keeps it nowhere else.

import "@/components/generation/generation.css"; // .quote-warn and .checks, as the quote dialog uses them
import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { Badge, type BadgeTone } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Dialog } from "@/components/Dialog";
import { EmptyState } from "@/components/EmptyState";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { isTeam, useSession } from "@/lib/session/SessionProvider";
import { useCan } from "@/lib/session/useCan";

type Token = components["schemas"]["TokenOut"];
type Created = components["schemas"]["TokenCreated"];
type Call = components["schemas"]["AgentCallOut"];

const SCOPES: { key: string; label: string; hint: string }[] = [
  { key: "read", label: "Read", hint: "See projects, scripts, shots, takes and reviews." },
  { key: "write", label: "Write", hint: "Create and change work: projects, scripts, shots, tasks." },
  { key: "generate", label: "Generate", hint: "Say yes to quotes, which spends money or GPU time." },
  { key: "review", label: "Review", hint: "Approve or reject other people's work." },
];

const EXPIRY: { days: number | null; label: string }[] = [
  { days: null, label: "Never" },
  { days: 7, label: "In 7 days" },
  { days: 30, label: "In 30 days" },
  { days: 90, label: "In 90 days" },
];

const STATE_TONE: Record<string, BadgeTone> = { active: "stamp", expired: "neutral", revoked: "bad" };
const when = (s: string | null | undefined) => (s ? new Date(s).toLocaleString() : "–");

export function ConnectPage() {
  const { me } = useSession();
  const say = useToast();
  const canManage = useCan("tokens.manage");
  const canAdmin = useCan("tokens.admin");
  const [all, setAll] = useState(false);
  const [tokens, setTokens] = useState<Token[] | null>(null);
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<Created | null>(null);
  const [testing, setTesting] = useState<Token | null>(null);

  const team = isTeam(me) && !!canAdmin;
  const load = useCallback(async () => {
    try {
      setTokens(await api.get<Token[]>(`/tokens${all ? "?all=true" : ""}`));
    } catch (e) {
      setTokens([]);
      say(e instanceof Error ? e.message : "Could not load the tokens.", { bad: true });
    }
  }, [all, say]);

  useEffect(() => {
    if (canManage) void load();
  }, [canManage, load]);

  const revoke = async (t: Token) => {
    try {
      await api.post(`/tokens/${t.id}/revoke`, {});
      say(`Revoked ${t.name}. Its next call is refused.`);
      void load();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not revoke.", { bad: true });
    }
  };

  return (
    <WorkspaceShell>
      <div className="page-head">
        <h1>Connect Claude</h1>
        <p className="hint">
          Give Claude Code or Claude Desktop a token, and it can work in Studio as you, with the rights you choose. Every call lands in the audit log, and you can revoke a token
          at any time.
        </p>
      </div>
      {canManage === false ? (
        <EmptyState>Connecting Claude is for the production team.</EmptyState>
      ) : (
        <Card
          title="Tokens"
          meta={
            <span className="row">
              {team && (
                <label className="row small">
                  <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Everyone&rsquo;s tokens
                </label>
              )}
              <Button variant="primary" size="small" onClick={() => setCreating(true)}>
                New token
              </Button>
            </span>
          }
        >
          {tokens === null ? (
            <p className="muted">Loading…</p>
          ) : tokens.length === 0 ? (
            <p className="muted" data-testid="no-tokens">
              No tokens yet. Make one for each place you run Claude.
            </p>
          ) : (
            <table className="ledger" data-testid="tokens">
              <thead>
                <tr>
                  <th>Name</th>
                  {all && <th>Owner</th>}
                  <th>Scopes</th>
                  <th>Project</th>
                  <th>Prefix</th>
                  <th>Created</th>
                  <th>Last used</th>
                  <th>State</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {tokens.map((t) => (
                  <tr key={t.id} data-token={t.name} data-state={t.state}>
                    <td>{t.name}</td>
                    {all && <td>{t.owner_name}</td>}
                    <td>{t.scopes.join(", ")}</td>
                    <td>{t.project_title ?? "All projects"}</td>
                    <td className="mono">{t.prefix}…</td>
                    <td>{when(t.created_at)}</td>
                    <td>{when(t.last_used_at)}</td>
                    <td>
                      <Badge tone={STATE_TONE[t.state] ?? "neutral"}>{t.state}</Badge>
                    </td>
                    <td className="row">
                      <Button size="small" variant="quiet" onClick={() => setTesting(t)}>
                        Test connection
                      </Button>
                      {t.state === "active" && (
                        <Button size="small" variant="quiet" onClick={() => void revoke(t)}>
                          Revoke
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      )}
      {creating && (
        <NewTokenDialog
          onClose={() => setCreating(false)}
          onCreated={(c) => {
            setCreating(false);
            setCreated(c);
            void load();
          }}
        />
      )}
      {created && <RevealDialog created={created} onClose={() => setCreated(null)} />}
      {testing && <TestDialog token={testing} onClose={() => setTesting(null)} />}
    </WorkspaceShell>
  );
}

function NewTokenDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (c: Created) => void }) {
  const id = useId();
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<Set<string>>(new Set(["read", "write"]));
  const [project, setProject] = useState("");
  const [days, setDays] = useState<string>("");
  const [projects, setProjects] = useState<{ id: string; title: string }[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .get<{ id: string; title: string }[]>("/projects")
      .then(setProjects)
      .catch(() => setProjects([]));
  }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const expires = days ? new Date(Date.now() + Number(days) * 86_400_000).toISOString() : null;
      onCreated(await api.post<Created>("/tokens", { name: name.trim(), scopes: SCOPES.map((s) => s.key).filter((k) => scopes.has(k)), project_id: project || null, expires_at: expires }));
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : "Could not make the token.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onClose={onClose} title="New token">
      <form onSubmit={submit} data-testid="new-token">
        <Field label="Name" htmlFor={`${id}-name`} hint="Where it will live, e.g. “Laptop – Claude Code”.">
          <Input id={`${id}-name`} value={name} maxLength={80} required onChange={(e) => setName(e.target.value)} />
        </Field>
        <fieldset className="field">
          <legend className="label">What Claude may do</legend>
          <ul className="checks">
            {SCOPES.map((s) => (
              <li key={s.key}>
                <label>
                  <input
                    type="checkbox"
                    checked={scopes.has(s.key)}
                    onChange={(e) =>
                      setScopes((cur) => {
                        const n = new Set(cur);
                        if (e.target.checked) n.add(s.key);
                        else n.delete(s.key);
                        return n;
                      })
                    }
                  />{" "}
                  {s.label}
                </label>{" "}
                <span className="small muted">{s.hint}</span>
              </li>
            ))}
          </ul>
          <p className="hint">The token never has more rights than your role; leave Generate off and Claude can quote but never spend.</p>
        </fieldset>
        <Field label="Project" htmlFor={`${id}-project`} hint="Bind the token to one project; other projects then do not exist for it.">
          <select id={`${id}-project`} className="input" value={project} onChange={(e) => setProject(e.target.value)}>
            <option value="">All my projects</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Expires" htmlFor={`${id}-expiry`}>
          <select id={`${id}-expiry`} className="input" value={days} onChange={(e) => setDays(e.target.value)}>
            {EXPIRY.map((x) => (
              <option key={x.label} value={x.days ?? ""}>
                {x.label}
              </option>
            ))}
          </select>
        </Field>
        {error && (
          <p className="err" role="alert">
            {error}
          </p>
        )}
        <div className="row" style={{ marginTop: 14 }}>
          <Button type="submit" variant="primary" busy={busy} disabled={!name.trim() || scopes.size === 0}>
            Make token
          </Button>
          <Button variant="quiet" onClick={onClose}>
            Cancel
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/** The one time the value is shown: the token, the Claude Code command and the Claude Desktop block. */
function RevealDialog({ created, onClose }: { created: Created; onClose: () => void }) {
  const say = useToast();
  const copy = async (text: string, what: string) => {
    try {
      await navigator.clipboard.writeText(text);
      say(`Copied the ${what}.`);
    } catch {
      say("Copy did not work; select the text and copy it.", { bad: true });
    }
  };
  return (
    <Dialog open onClose={onClose} title={`Token “${created.token.name}”`}>
      <div data-testid="token-reveal">
        <p className="quote-warn" role="status">
          This is the only time Studio shows this token. Put it in Claude now; afterwards only its prefix ({created.token.prefix}…) is shown.
        </p>
        <h4>Token</h4>
        <pre className="mono" data-testid="token-value">
          {created.value}
        </pre>
        <h4>Claude Code</h4>
        <pre className="mono" data-testid="claude-code">
          {created.snippets.claude_code}
        </pre>
        <Button size="small" onClick={() => void copy(created.snippets.claude_code, "command")}>
          Copy command
        </Button>
        <h4>Claude Desktop</h4>
        <p className="small muted">Add this to Claude Desktop&rsquo;s config file, then restart it.</p>
        <pre className="mono" data-testid="claude-desktop">
          {created.snippets.claude_desktop}
        </pre>
        <Button size="small" onClick={() => void copy(created.snippets.claude_desktop, "config")}>
          Copy config
        </Button>
        <div className="row" style={{ marginTop: 14 }}>
          <Button variant="primary" onClick={onClose}>
            I&rsquo;ve stored it
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

/** "Test connection": the last call made with this token, or what to do when there is none yet. */
function TestDialog({ token, onClose }: { token: Token; onClose: () => void }) {
  const [calls, setCalls] = useState<Call[] | null>(null);
  const check = useCallback(async () => {
    setCalls(null);
    setCalls(await api.get<Call[]>(`/agent/calls?token_id=${encodeURIComponent(token.id)}`).catch(() => []));
  }, [token.id]);
  useEffect(() => {
    void check();
  }, [check]);
  const last = calls?.[0];
  return (
    <Dialog open onClose={onClose} title={`Test “${token.name}”`}>
      <div data-testid="token-test">
        {calls === null ? (
          <p className="muted">Checking…</p>
        ) : last ? (
          <p data-testid="last-call" data-tool={last.tool ?? ""}>
            Last call: <b>{last.tool ?? last.agent}</b> · {last.decision}
            {last.status_code != null && <> · {last.status_code}</>} · {when(last.at)}
          </p>
        ) : (
          <div data-testid="no-call">
            <p>
              <b>No call yet.</b> Studio hasn&rsquo;t heard from this token. Check:
            </p>
            <ol className="small">
              <li>You ran the Claude Code command, or added the block to Claude Desktop and restarted it.</li>
              <li>The token is active (not revoked or expired).</li>
              <li>Ask Claude: &ldquo;Which Studio workspace am I connected to?&rdquo; It answers with a <span className="mono">whoami</span> call.</li>
            </ol>
          </div>
        )}
        <div className="row" style={{ marginTop: 14 }}>
          <Button onClick={() => void check()}>Check again</Button>
          <Button variant="quiet" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
