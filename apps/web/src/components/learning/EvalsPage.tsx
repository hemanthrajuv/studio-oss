// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./learning.css";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { EmptyState } from "@/components/EmptyState";
import { JudgesPanel } from "@/components/evals/JudgesPanel";
import { OnlinePanel } from "@/components/evals/OnlinePanel";
import { CompareInArena } from "@/components/arena/CompareInArena";
import { VariantRunCard } from "@/components/evals/VariantRunCard";
import { QuoteDialog } from "@/components/generation/QuoteDialog";
import { Tabs } from "@/components/Tabs";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import type { VariantRun } from "@/lib/api/evals";
import type { Quote } from "@/lib/api/generation";
import {
  enc,
  pct,
  usd,
  type EvalQuote,
  type EvalRun,
  type EvalSet,
  type PromptDetail,
  type PromptRow,
  type RubricDetail,
  type RubricRow,
} from "@/lib/api/learning";
import { useCan } from "@/lib/session/useCan";

/** Variant and monitor runs (evals-and-arena) share the list with learning-loop's candidate-versus-live runs. */
const isVariant = (r: EvalRun | VariantRun): r is VariantRun => r.mode === "variants" || r.mode === "monitor";

const CASE_WARN = 10; // design: eval sets below 10 cases show a warning

/** Screen 12: eval runs with per-criterion bars and cost; rubrics with criteria, weights and judge agreement. */
export function EvalsPage() {
  const params = useSearchParams();
  const router = useRouter();
  const canRun = useCan("evals.run");
  const [runs, setRuns] = useState<(EvalRun | VariantRun)[] | null>(null);
  const [rubrics, setRubrics] = useState<RubricDetail[] | null>(null);
  const [agreeOf, setAgreeOf] = useState<Record<string, RubricRow>>({});
  const [labels, setLabels] = useState<Record<string, string>>({});
  const [denied, setDenied] = useState<string | null>(null);
  const [asking, setAsking] = useState<{ prompt?: string; candidate?: string } | null>(null);

  const loadRuns = useCallback(async () => {
    try {
      setRuns(await api.get<(EvalRun | VariantRun)[]>("/evals/runs"));
    } catch (e) {
      setDenied(e instanceof ApiError && e.status === 403 ? "Evals are for the production team." : String((e as Error).message ?? e));
    }
  }, []);

  useEffect(() => {
    void loadRuns();
    api.get<RubricRow[]>("/rubrics").then(
      async (rows) => {
        setAgreeOf(Object.fromEntries(rows.map((r) => [r.key, r])));
        setRubrics(await Promise.all(rows.map((r) => api.get<RubricDetail>(`/rubrics/${enc(r.key)}`))));
      },
      () => setRubrics([]),
    );
  }, [loadRuns]);

  // Open the quote dialog from the prompt page's Run eval (?prompt=…&candidate=…).
  useEffect(() => {
    const prompt = params.get("prompt");
    if (prompt) setAsking({ prompt, candidate: params.get("candidate") ?? undefined });
  }, [params]);

  // Version labels for "v7 vs v6", read once per prompt key.
  useEffect(() => {
    const keys = [...new Set((runs ?? []).filter((r) => !isVariant(r)).map((r) => r.prompt_key))];
    keys.forEach((k) =>
      api.get<PromptDetail>(`/prompts/${enc(k)}`).then(
        (d) => setLabels((l) => ({ ...l, ...Object.fromEntries(d.versions.map((v) => [v.id, v.label])) })),
        () => undefined,
      ),
    );
  }, [runs]);

  // A run still going is checked again every few seconds.
  useEffect(() => {
    if (!runs?.some((r) => r.status === "running" || r.status === "queued")) return;
    const t = setTimeout(() => void loadRuns(), 2500);
    return () => clearTimeout(t);
  }, [runs, loadRuns]);

  const rubricOfVersion = useMemo(() => {
    const m: Record<string, { key: string; label: string; names: Record<string, string> }> = {};
    (rubrics ?? []).forEach((r) =>
      r.versions.forEach((v) => {
        m[v.id] = { key: r.key, label: v.label, names: Object.fromEntries(v.criteria.map((c) => [c.key, c.name || c.key])) };
      }),
    );
    return m;
  }, [rubrics]);

  const close = () => {
    setAsking(null);
    if (params.get("prompt")) router.replace("/evals");
  };

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">Evals &amp; rubrics</h1>
        <p className="lede2">
          Rubrics say what “good” means. Evals replay saved cases against a new prompt before anything goes live. Agreement
          shows how often the AI judge matches your people.
        </p>
        {denied ? (
          <EmptyState>{denied}</EmptyState>
        ) : (
          <Tabs
            label="Evals"
            initial={params.get("tab") ?? (params.get("monitor") ? "online" : "runs")}
            items={[
              {
                id: "runs",
                label: "Runs",
                content: (
          <div className="ll-cols">
            <section data-testid="eval-runs">
              <div className="row" style={{ justifyContent: "space-between" }}>
                <h2>Runs</h2>
                {canRun && <Button onClick={() => setAsking({})}>New eval</Button>}
              </div>
              {!runs ? (
                <p className="muted">Loading…</p>
              ) : runs.length === 0 ? (
                <p className="muted">No eval runs yet. Run one from a candidate prompt.</p>
              ) : (
                runs.map((r) =>
                  isVariant(r) ? (
                    <VariantRunCard key={r.id} r={r}>
                      {r.status === "done" && r.mode === "variants" && r.variants.length > 1 && (
                        <CompareInArena
                          pool={{
                            title: `${r.prompt_key}: ${r.variants.length} variants`,
                            source: "eval_run",
                            source_ref: r.id,
                          }}
                        />
                      )}
                    </VariantRunCard>
                  ) : (
                    <RunCard key={r.id} r={r} labels={labels} rubric={rubricOfVersion[r.rubric_version_id]} agree={agreeOf} />
                  ),
                )
              )}
            </section>
            <section data-testid="rubrics">
              <h2>Rubrics</h2>
              {!rubrics ? <p className="muted">Loading…</p> : rubrics.map((r) => <RubricCard key={r.key} r={r} />)}
            </section>
          </div>
                ),
              },
              { id: "online", label: "Online", content: <OnlinePanel focus={params.get("monitor")} onRuns={loadRuns} /> },
              { id: "judges", label: "Judges", content: <JudgesPanel /> },
            ]}
          />
        )}
      </div>
      {asking && (
        <RunDialog
          prompt={asking.prompt}
          candidate={asking.candidate}
          onClose={close}
          onStarted={async () => {
            close();
            await loadRuns();
          }}
        />
      )}
    </WorkspaceShell>
  );
}

function RunCard({
  r,
  labels,
  rubric,
  agree,
}: {
  r: EvalRun;
  labels: Record<string, string>;
  rubric?: { key: string; label: string; names: Record<string, string> };
  agree: Record<string, RubricRow>;
}) {
  const done = r.status === "done";
  const crit = Object.entries(r.by_criterion);
  const a = rubric ? agree[rubric.key]?.agreement : undefined;
  const v = (id: string) => (labels[id] ? `v${labels[id]}` : id.slice(0, 6));
  return (
    <div className="card pad" data-testid="eval-run" data-run={r.id} data-status={r.status} style={{ marginBottom: 18 }}>
      <div className="ll-runhead">
        <span>
          <b>run-{r.id.slice(0, 6)}</b> · <Link href={`/prompts/${enc(r.prompt_key)}?v=${enc(r.candidate_version_id)}`}>{r.prompt_key}</Link>{" "}
          {v(r.candidate_version_id)} vs {v(r.live_version_id)}
          {rubric && (
            <span className="small muted">
              {" "}
              · rubric {rubric.key} v{rubric.label}
            </span>
          )}
        </span>
        {done ? (
          <Badge tone={r.won ? "stamp" : "bad"}>{r.won ? "passed" : "blocked"}</Badge>
        ) : (
          <Badge tone={r.status === "failed" ? "bad" : "neutral"}>{r.status}</Badge>
        )}
      </div>
      <div className="nums" data-testid="run-nums">
        <div>
          <b>{r.candidate_mean == null ? "—" : r.candidate_mean.toFixed(2)}</b>
          <span>new (was {r.live_mean == null ? "—" : r.live_mean.toFixed(2)})</span>
        </div>
        <div>
          <b>
            {r.candidate_passed ?? "—"}/{r.cases}
          </b>
          <span>cases passed (live {r.live_passed ?? "—"})</span>
        </div>
        <div>
          <b>{pct(a?.rate)}</b>
          <span>judge = human</span>
        </div>
        <div>
          <b>{usd(r.cost_usd)}</b>
          <span>eval cost</span>
        </div>
      </div>
      {crit.length > 0 && (
        <div className="ll-bars" data-testid="run-bars">
          {crit.map(([k, s]) => (
            <div className="b" key={k}>
              <span>{rubric?.names[k] ?? k}</span>
              <span className="m" title={`live ${s.live ?? "—"}`}>
                <i style={{ width: `${Math.round((s.live ?? 0) * 100)}%` }} />
              </span>
              <span className="m new" title={`new ${s.candidate ?? "—"}`}>
                <i style={{ width: `${Math.round((s.candidate ?? 0) * 100)}%` }} />
              </span>
            </div>
          ))}
          <p className="small muted">Grey: live version. Blue: new version.</p>
        </div>
      )}
      {done && !r.won && (
        <p className="err small" data-testid="run-lost">
          Not better than {v(r.live_version_id)}: a higher mean needs at least as many passed cases. Not promoted.
        </p>
      )}
      {done && r.won && (
        <p className="small" data-testid="run-won">
          Beats {v(r.live_version_id)}. A lead can now{" "}
          <Link href={`/prompts/${enc(r.prompt_key)}?v=${enc(r.candidate_version_id)}`}>make {v(r.candidate_version_id)} live</Link>.
        </p>
      )}
      {r.cases < CASE_WARN && <p className="hint small">Only {r.cases} case{r.cases === 1 ? "" : "s"}: small sets can mislead.</p>}
      {(r.trace_id || done) && (
        <p className="small row" style={{ gap: 10 }}>
          {r.trace_id && <Link href={`/traces/${r.trace_id}`}>Open the trace</Link>}
          {done && (
            <CompareInArena
              pool={{
                title: `${r.prompt_key}: ${v(r.candidate_version_id)} vs ${v(r.live_version_id)}`,
                source: "eval_run",
                source_ref: r.id,
              }}
            />
          )}
        </p>
      )}
    </div>
  );
}

function RubricCard({ r }: { r: RubricDetail }) {
  const live = r.versions.find((v) => v.status === "live") ?? r.versions[0];
  if (!live) return null;
  // weights are relative (the story rubric uses 1.5 and 1), so show each as its share of the total
  const total = live.criteria.reduce((a, c) => a + c.weight, 0) || 1;
  return (
    <div className="card pad" data-testid="rubric" data-rubric={r.key} style={{ marginBottom: 18 }}>
      <p style={{ marginTop: 0 }}>
        <b>{r.title}</b> v{live.label}{" "}
        <span className="small muted">
          {r.applies_to.length > 0 && `· ${r.applies_to.join(", ")} `}· pass {live.pass_threshold}
        </span>
      </p>
      <ul className="ll-crit">
        {live.criteria.map((c) => (
          <li key={c.key}>
            <span>
              {c.name || c.key}{" "}
              {c.new && <Badge tone="flag">new</Badge>} {c.critical && <span className="small muted">critical</span>}
              <br />
              <small>{c.how}</small>
            </span>
            <span className="w">{Math.round((c.weight / total) * 100)}%</span>
          </li>
        ))}
      </ul>
      <p className="small muted" data-testid="rubric-agreement">
        {r.agreement.rate == null
          ? "No outputs with both a check and a verdict yet, so agreement is unknown."
          : `Judge agrees with people ${pct(r.agreement.rate)} of the time (${r.agreement.agree} of ${r.agreement.outputs}).`}
        {live.origin === "library" ? " Shipped version." : " This workspace's version."}
      </p>
    </div>
  );
}

/** Choose the candidate, eval set and project, see the quote, then the yes starts the run. */
function RunDialog({
  prompt,
  candidate,
  onClose,
  onStarted,
}: {
  prompt?: string;
  candidate?: string;
  onClose: () => void;
  onStarted: () => void;
}) {
  const say = useToast();
  const [prompts, setPrompts] = useState<PromptRow[]>([]);
  const [key, setKey] = useState(prompt ?? "");
  const [detail, setDetail] = useState<PromptDetail | null>(null);
  const [cand, setCand] = useState(candidate ?? "");
  const [sets, setSets] = useState<EvalSet[] | null>(null);
  const [setRef, setSetRef] = useState("");
  const [projects, setProjects] = useState<{ id: string; title: string }[]>([]);
  const [project, setProject] = useState("");
  const [quote, setQuote] = useState<EvalQuote | null>(null);
  const [paid, setPaid] = useState<Quote | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [setsDenied, setSetsDenied] = useState(false); // GET /eval-sets needs evals.manage (owner, director)

  useEffect(() => {
    api.get<PromptRow[]>("/prompts").then(setPrompts, () => setPrompts([]));
    api.get<{ id: string; title: string }[]>("/projects").then(
      (ps) => {
        setProjects(ps);
        if (ps.length === 1) setProject(ps[0].id);
      },
      () => setProjects([]),
    );
    api.get<EvalSet[]>("/eval-sets").then(setSets, (e) => {
      setSets([]);
      setSetsDenied(e instanceof ApiError && e.status === 403);
    });
  }, []);

  useEffect(() => {
    setDetail(null);
    if (!key) return;
    api.get<PromptDetail>(`/prompts/${enc(key)}`).then(
      (d) => {
        setDetail(d);
        setCand((c) => (d.versions.some((v) => v.id === c && v.status === "candidate") ? c : (d.versions.find((v) => v.status === "candidate")?.id ?? "")));
      },
      () => setDetail(null),
    );
  }, [key]);

  const forKey = useMemo(() => (sets ?? []).filter((s) => !s.prompt_key || s.prompt_key === key)
        // this prompt's own sets first, then sets for any prompt
        .sort((x, y) => Number(y.prompt_key === key) - Number(x.prompt_key === key)), [sets, key]);
  useEffect(() => {
    setSetRef(forKey[0]?.id ?? ""); // a new prompt (or the sets arriving) picks that prompt's first set again
  }, [forKey]);

  const ask = async () => {
    setBusy(true);
    setError(null);
    try {
      setQuote(
        await api.post<EvalQuote>("/evals/quote", { prompt_key: key, candidate_version_id: cand, eval_set: setRef, project_id: project }),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not quote the eval.");
    } finally {
      setBusy(false);
    }
  };

  const start = async () => {
    if (!quote) return;
    setBusy(true);
    setError(null);
    try {
      await api.post<EvalRun>("/evals/runs", { quote_id: quote.quote_id });
      say("Eval started.");
      onStarted();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start the eval.");
      setBusy(false);
    }
  };

  const yes = async () => {
    if (!quote) return;
    if (!quote.paid) return start();
    setPaid(await api.get<Quote>(`/quotes/${quote.quote_id}`)); // the normal quote dialog: items, budget, licence notes
  };

  const candidates = (detail?.versions ?? []).filter((v) => v.status === "candidate");
  const chosenSet = forKey.find((s) => s.id === setRef);

  if (paid)
    return (
      <QuoteDialog
        quote={paid}
        onClose={() => setPaid(null)}
        onAccepted={async () => {
          setPaid(null);
          await start();
        }}
      />
    );

  return (
    <Dialog open onClose={onClose} title="Run an eval">
      <div data-testid="eval-dialog" className="stack" style={{ display: "grid", gap: 12 }}>
        <label>
          Prompt{" "}
          <select aria-label="Prompt" value={key} disabled={!!quote} onChange={(e) => setKey(e.target.value)}>
            <option value="">Choose a prompt</option>
            {prompts.map((p) => (
              <option key={p.key} value={p.key}>
                {p.key}
              </option>
            ))}
          </select>
        </label>
        <label>
          Candidate{" "}
          <select aria-label="Candidate" value={cand} disabled={!!quote} onChange={(e) => setCand(e.target.value)}>
            {candidates.length === 0 && <option value="">No candidate versions</option>}
            {candidates.map((v) => (
              <option key={v.id} value={v.id}>
                v{v.label} against live v{detail?.live.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Eval set{" "}
          <select aria-label="Eval set" value={setRef} disabled={!!quote} onChange={(e) => setSetRef(e.target.value)}>
            {forKey.length === 0 && <option value="">No eval set for this prompt</option>}
            {forKey.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} · {s.cases} case{s.cases === 1 ? "" : "s"}
                {s.read_only ? " · shipped" : ""}
              </option>
            ))}
          </select>
        </label>
        {setsDenied && (
          <p className="hint small" data-testid="eval-sets-denied">
            Only an owner or a director can see eval sets. Ask one of them to run this eval.
          </p>
        )}
        {chosenSet && chosenSet.cases < CASE_WARN && <p className="hint small">Fewer than {CASE_WARN} cases: treat the result as a hint.</p>}
        <label>
          Charge to project{" "}
          <select aria-label="Project" value={project} disabled={!!quote} onChange={(e) => setProject(e.target.value)}>
            <option value="">Choose a project</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title}
              </option>
            ))}
          </select>
        </label>
        {quote && (
          <div className="nums" data-testid="eval-quote">
            <div>
              <b>{quote.cases}</b>
              <span>cases × 2 versions</span>
            </div>
            <div>
              <b>{usd(quote.generation_usd)}</b>
              <span>generation</span>
            </div>
            <div>
              <b>{usd(quote.judge_usd, 2)}</b>
              <span>AI judge</span>
            </div>
            <div>
              <b data-testid="eval-quote-total">{usd(quote.total_usd)}</b>
              <span>{Number(quote.gpu_seconds) > 0 ? `${Math.round(Number(quote.gpu_seconds))}s GPU` : "total"}</span>
            </div>
          </div>
        )}
        {error && (
          <p className="err" role="alert" data-testid="eval-error">
            {error}
          </p>
        )}
        <div className="row">
          {!quote ? (
            <Button variant="primary" busy={busy} disabled={!key || !cand || !setRef || !project} onClick={ask}>
              Get a quote
            </Button>
          ) : (
            <>
              <Button variant="primary" busy={busy} onClick={yes}>
                {quote.paid ? `Approve ${usd(quote.total_usd)} and run` : "Run the eval"}
              </Button>
              <Button variant="quiet" onClick={() => setQuote(null)}>
                Change
              </Button>
            </>
          )}
          <Button variant="quiet" onClick={onClose}>
            Cancel
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
