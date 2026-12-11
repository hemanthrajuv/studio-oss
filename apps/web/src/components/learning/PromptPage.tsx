// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "../writing/writing.css";
import "./learning.css";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { Field } from "@/components/Field";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import { enc, pct, type PromptDetail, type PromptVersion } from "@/lib/api/learning";
import { shortDate } from "@/lib/people";
import { useCan } from "@/lib/session/useCan";

const SOURCE: Record<string, string> = {
  person: "written by a person",
  pack: "from a content pack",
  company: "published from a company",
  cluster: "from a rejection pattern",
};

/**
 * Screen 10, one prompt: the versions rail, the chosen version's why, text and change from the one before,
 * its numbers, and Run eval / Make live / Roll back / New version, each shown only with its permission.
 */
export function PromptPage({ promptKey, version }: { promptKey: string; version?: string | null }) {
  const say = useToast();
  const router = useRouter();
  const canEdit = useCan("prompts.edit");
  const canPromote = useCan("prompts.promote");
  const canEval = useCan("evals.run");
  const [p, setP] = useState<PromptDetail | null>(null);
  const [missing, setMissing] = useState<string | null>(null);
  const [sel, setSel] = useState<string | null>(version ?? null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [ackJudge, setAckJudge] = useState<string | null>(null); // evals-and-arena 4.4: the uncalibrated judge to accept
  const [busy, setBusy] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);

  const load = useCallback(async () => {
    try {
      setP(await api.get<PromptDetail>(`/prompts/${enc(promptKey)}`));
    } catch (e) {
      setMissing(
        e instanceof ApiError && e.status === 404
          ? "There is no prompt with that key."
          : e instanceof ApiError && e.status === 403
            ? "The prompt library is for the production team."
            : String((e as Error).message ?? e),
      );
    }
  }, [promptKey]);

  useEffect(() => {
    void load();
  }, [load]);

  if (missing || !p) {
    return (
      <WorkspaceShell>
        <div className="wide">
          {missing ? (
            <EmptyState action={<Link className="btn" href="/prompts">Prompt library</Link>}>
              {missing}
            </EmptyState>
          ) : (
            <p className="muted">Loading…</p>
          )}
        </div>
      </WorkspaceShell>
    );
  }

  // versions come newest first; the rail shows them oldest at the bottom like the writing stack
  const vs = p.versions;
  const v: PromptVersion =
    vs.find((x) => x.id === sel) ?? vs.find((x) => x.status === "candidate") ?? vs.find((x) => x.status === "live") ?? vs[0];
  const canRollBack = p.history.some((h) => h.kind === "promote" || h.kind === "rollback");

  const act = async (what: string, run: () => Promise<PromptDetail>, done: (d: PromptDetail) => string) => {
    setBusy(what);
    setRefusal(null);
    try {
      const d = await run();
      setP(d);
      say(done(d));
    } catch (e) {
      setRefusal(e instanceof Error ? e.message : "Refused.");
    } finally {
      setBusy(null);
    }
  };

  // the winning run's judge may be uncalibrated: the API refuses until the promoter accepts that, and records it
  const makeLive = (ack = false) => {
    setAckJudge(null);
    return act(
      "live",
      () =>
        api
          .post<PromptDetail>(`/prompts/${enc(p.key)}/versions/${enc(v.id)}/promote`, ack ? { uncalibrated_ack: true } : undefined)
          .catch((e) => {
            if (e instanceof ApiError && (e.body as { error?: string } | undefined)?.error === "uncalibrated_judge") setAckJudge(e.message);
            throw e;
          }),
      (d) => {
        setSel(d.live.id);
        return `v${d.live.label} is live. The version before it is kept for roll back.`;
      },
    );
  };

  const rollBack = () =>
    act(
      "rollback",
      () => api.post<PromptDetail>(`/prompts/${enc(p.key)}/rollback`),
      (d) => {
        setSel(d.live.id);
        return `Rolled back: v${d.live.label} is live again.`;
      },
    );

  // learning-loop 6.6: the eval is quoted and started on the Evals page (eval set, project, cost, the yes).
  const runEval = () => router.push(`/evals?prompt=${enc(p.key)}&candidate=${enc(v.id)}`);

  const ev = v.stats.eval as { score?: number | null; won?: boolean | null; status?: string } | null;
  const variables = v.variables;

  return (
    <WorkspaceShell>
      <div className="wr" data-testid="prompt-page">
        <div className="desk">
          <aside className="stack">
            <h4>Versions</h4>
            <ol>
              {[...vs].reverse().map((x) => (
                <li key={x.id}>
                  <button type="button" aria-current={x.id === v.id ? "true" : undefined} onClick={() => setSel(x.id)} data-version={x.label}>
                    <span className="edge" />
                    <span className="v">
                      v{x.label}
                      {x.status === "live" && <span className="ok">live</span>}
                      {x.status === "candidate" && (
                        <span className="ok" style={{ color: "var(--flag-ink)", background: "var(--flag)", padding: "0 4px" }}>
                          test
                        </span>
                      )}
                    </span>
                    <span className="meta">
                      {shortDate(x.created_at)} ·{" "}
                      {x.stats.eval && (x.stats.eval as { score?: number | null }).score != null
                        ? `score ${((x.stats.eval as { score: number }).score).toFixed(2)}`
                        : "not evaluated"}
                    </span>
                  </button>
                </li>
              ))}
            </ol>
          </aside>
          <article className="page" style={{ minHeight: 0 }}>
            <div className="page-head">
              <span>
                <b>{p.title}</b> · v{v.label}
              </span>
              <span>
                <Badge tone={v.status === "live" ? "stamp" : v.status === "candidate" ? "flag" : "neutral"}>{v.status}</Badge>{" "}
                <span className="mono">{p.key}</span>
              </span>
            </div>
            <div className="vpage">
              <p className="why" data-testid="version-why">
                {v.why || "No note on why this version was made."}
              </p>
              <p className="small muted">
                {SOURCE[v.source] ?? v.source}
                {v.source_ref ? ` · ${v.source_ref}` : ""}
                {v.origin === "company" ? " · this workspace's version" : " · shipped library"}
              </p>
              <pre data-testid="version-text">{v.text}</pre>
              {v.previous_label && (
                <>
                  <p className="small muted">Changed from v{v.previous_label}:</p>
                  <Diff lines={v.diff} />
                </>
              )}
            </div>
            <div className="nums" data-testid="version-nums">
              <div>
                <b>{ev?.score != null ? ev.score.toFixed(2) : "—"}</b>
                <span>rubric score{ev?.won != null ? (ev.won ? " · won" : " · lost") : ""}</span>
              </div>
              <div>
                <b>{pct(v.stats.approval_rate)}</b>
                <span>human approval</span>
              </div>
              <div>
                <b>{v.stats.uses}</b>
                <span>uses</span>
              </div>
              <div>
                <b>{p.model_families.length}</b>
                <span>models tested</span>
              </div>
            </div>
            {ackJudge ? (
              <div className="card pad" role="alertdialog" aria-label="Uncalibrated judge" data-testid="uncalibrated-ack">
                <p style={{ marginTop: 0 }}>{ackJudge}</p>
                <p className="small muted">People have not yet checked this AI judge against their own labels, so its win may not hold up.</p>
                <div className="row" style={{ gap: 8 }}>
                  <Button variant="stamp" busy={busy === "live"} onClick={() => void makeLive(true)}>
                    Accept the uncalibrated judge and make v{v.label} live
                  </Button>
                  <Button variant="quiet" onClick={() => setAckJudge(null)}>
                    Cancel
                  </Button>
                </div>
              </div>
            ) : refusal && (
              <p className="err" role="alert" data-testid="prompt-refusal">
                {refusal}
              </p>
            )}
            <div className="row">
              {v.status === "candidate" && canEval && (
                <Button variant="primary" busy={busy === "eval"} onClick={runEval}>
                  Run eval
                </Button>
              )}
              {v.status === "candidate" && canPromote && (
                <Button variant="stamp" busy={busy === "live"} onClick={() => void makeLive()}>
                  Make v{v.label} live
                </Button>
              )}
              {v.status === "live" && canPromote && canRollBack && (
                <Button busy={busy === "rollback"} onClick={rollBack}>
                  Roll back
                </Button>
              )}
              {canEdit && !editing && (
                <Button variant="quiet" onClick={() => setEditing(true)}>
                  Edit as a new version
                </Button>
              )}
            </div>
            {editing && (
              <NewVersionForm
                base={v}
                onCancel={() => setEditing(false)}
                onSaved={async (nv) => {
                  setEditing(false);
                  await load();
                  setSel(nv.id);
                  say(`v${nv.label} saved as a candidate. v${p.live.label} stays live.`);
                }}
                promptKey={p.key}
              />
            )}
          </article>
          <aside className="wr-margin">
            <section>
              <h4>Works with</h4>
              <p className="hint">{p.model_families.join(" · ") || "Any model"}</p>
              {p.scenario && <p className="hint">Scenario: {p.scenario.replace(/-/g, " ")}</p>}
            </section>
            <section>
              <h4>Variables</h4>
              <p className="hint mono">{variables.length ? variables.map((x) => `{{${x}}}`).join("  ") : "None"}</p>
            </section>
            <section>
              <h4>History</h4>
              {p.history.length === 0 ? (
                <p className="hint">No changes yet.</p>
              ) : (
                <ul className="notes" data-testid="prompt-history">
                  {p.history.slice(0, 12).map((h, i) => (
                    <li key={i}>
                      {historyLine(h)}
                      <small>
                        {h.by ? `${h.by} · ` : ""}
                        {shortDate(h.at as string)}
                      </small>
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <section>
              <h4>Rule</h4>
              <p className="hint">
                A version goes live only after it beats the live one in an eval on the current rubric and a person approves it.
                Roll back needs no eval.
              </p>
            </section>
          </aside>
        </div>
      </div>
    </WorkspaceShell>
  );
}

function historyLine(h: Record<string, unknown>): string {
  const to = h.to ? `v${h.to}` : "";
  switch (h.kind) {
    case "seed":
      return `Started on ${to}`;
    case "promote":
      return `${to} made live${h.from ? `, replacing v${h.from}` : ""}`;
    case "rollback":
      return `Rolled back to ${to}${h.from ? ` from v${h.from}` : ""}`;
    case "version":
      return `New version ${to}${h.from ? ` from v${h.from}` : ""}`;
    default:
      return `${String(h.kind)} ${to}`;
  }
}

function Diff({ lines }: { lines: string[] }) {
  const body = lines.filter((l) => !l.startsWith("---") && !l.startsWith("+++"));
  if (body.length === 0) return <p className="small muted">No text change.</p>;
  return (
    <pre className="ll-diff" data-testid="version-diff">
      {body.map((l, i) => (
        <span key={i} className={l.startsWith("+") ? "add" : l.startsWith("-") ? "del" : l.startsWith("@@") ? "hunk" : undefined}>
          {l}
          {"\n"}
        </span>
      ))}
    </pre>
  );
}

function NewVersionForm({
  promptKey,
  base,
  onCancel,
  onSaved,
}: {
  promptKey: string;
  base: PromptVersion;
  onCancel: () => void;
  onSaved: (v: PromptVersion) => void;
}) {
  const id = useId();
  const [text, setText] = useState(base.text);
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onSaved(await api.post<PromptVersion>(`/prompts/${enc(promptKey)}/versions`, { text, why: why.trim(), base_version_id: base.id }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the version.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={save} noValidate style={{ marginTop: 22 }} data-testid="new-version">
      <Field label={`New version from v${base.label}`} htmlFor={`${id}-text`} hint="Versions never change once saved: this makes a candidate.">
        <textarea id={`${id}-text`} className="note mono" rows={8} value={text} onChange={(e) => setText(e.target.value)} />
      </Field>
      <Field label="Why" htmlFor={`${id}-why`} error={error}>
        <textarea id={`${id}-why`} className="note" rows={2} value={why} placeholder="What it fixes" onChange={(e) => setWhy(e.target.value)} />
      </Field>
      <div className="row">
        <Button type="submit" variant="primary" busy={busy} disabled={!text.trim() || text === base.text}>
          Save as candidate
        </Button>
        <Button variant="quiet" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
