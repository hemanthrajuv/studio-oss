// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "../learning/learning.css";
import Link from "next/link";
import { Fragment, useCallback, useEffect, useState } from "react";
import { Badge, type BadgeTone } from "@/components/Badge";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { api } from "@/lib/api/client";
import { withInterval, type Figures, type Interval, type Judge, type JudgeDetail } from "@/lib/api/evals";
import { useCan } from "@/lib/session/useCan";

const TONE: Record<Judge["status"], BadgeTone> = { calibrated: "stamp", provisional: "flag", failed: "bad", uncalibrated: "neutral" };

const pctI = (x: number | null | undefined, ci?: Interval) =>
  x == null ? "—" : ci ? `${Math.round(x * 100)}% (${Math.round(ci[0] * 100)}–${Math.round(ci[1] * 100)}%)` : `${Math.round(x * 100)}%`;

/** One set of figures: agreement and false pass as rates, kappa as a number, each with its 95% interval. */
function FiguresLine({ f, label }: { f: Figures; label?: string }) {
  const iv = f.intervals ?? {};
  return (
    <span className="small" data-testid="judge-figures">
      {label && <span className="muted">{label}: </span>}
      agreement {pctI(f.agreement, iv.agreement)} · kappa {withInterval(f.kappa, iv.kappa)} · false pass {pctI(f.false_pass, iv.false_pass)} ·{" "}
      {f.n ?? 0} label{f.n === 1 ? "" : "s"}
      {f.human_kappa != null && <> · people agree with each other at kappa {f.human_kappa.toFixed(2)}</>}
    </span>
  );
}

/**
 * The Judges tab (evals-and-arena 4.5): every judge (judge model × judge prompt × rubric version) with its status
 * and calibration figures against blind human labels, and the label tasks that produce them.
 */
export function JudgesPanel() {
  const say = useToast();
  const canManage = useCan("evals.manage");
  const canLabel = useCan("evals.label");
  const [judges, setJudges] = useState<Judge[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [detail, setDetail] = useState<Record<string, JudgeDetail>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setJudges(await api.get<Judge[]>("/judges"));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  const loadDetail = useCallback(async (ref: string) => {
    const d = await api.get<JudgeDetail>(`/judges/${encodeURIComponent(ref)}`);
    setDetail((x) => ({ ...x, [ref]: d }));
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (open) void loadDetail(open).catch(() => undefined);
  }, [open, loadDetail]);

  // a sample is picked by a job: keep the open judge fresh while one of its tasks is still sampling
  const sampling = !!open && !!detail[open]?.label_tasks.some((t) => t.status === "sampling");
  useEffect(() => {
    if (!open || !sampling) return;
    const t = setInterval(() => void loadDetail(open).catch(() => undefined), 2000);
    return () => clearInterval(t);
  }, [open, sampling, loadDetail]);

  const sample = async (j: Judge) => {
    setBusy(j.ref);
    try {
      await api.post(`/judges/${encodeURIComponent(j.ref)}/label-tasks`, { n: 40 });
      say("Picking a sample of its outputs…");
      setOpen(j.ref);
      await loadDetail(j.ref);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not start a label task.");
    } finally {
      setBusy(null);
    }
  };

  if (error) return <p className="err">{error}</p>;
  return (
    <section data-testid="judges">
      <h2>Judges</h2>
      <p className="small muted">
        A judge is an AI model with a judging prompt and a rubric version. People label a sample of its outputs without seeing its scores;
        agreement, kappa and the false-pass rate (it passes what people fail) say how far to trust it. A new rubric version makes a new
        judge that starts uncalibrated.
      </p>
      {!judges ? (
        <p className="muted">Loading…</p>
      ) : judges.length === 0 ? (
        <p className="muted">No judges yet: one appears the first time a rubric scores an output.</p>
      ) : (
        <div className="card pad">
          <table className="ll-tlist" data-testid="judge-list">
            <thead>
              <tr>
                <th>Rubric</th>
                <th>Judge model</th>
                <th>Prompt</th>
                <th className="r">Uses</th>
                <th>Status</th>
                <th>Agreement</th>
                <th>False pass</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {judges.map((j) => {
                const f = j.figures;
                const d = detail[j.ref];
                return (
                  <Fragment key={j.ref}>
                    <tr data-testid="judge" data-judge={j.ref} data-status={j.status}>
                      <td>
                        <Button variant="quiet" size="small" aria-expanded={open === j.ref} onClick={() => setOpen(open === j.ref ? null : j.ref)}>
                          {j.rubric_key} v{j.rubric_label}
                        </Button>
                        <div className="small muted">{j.origin === "library" ? "shipped" : "used by your team"}</div>
                      </td>
                      <td className="small">{j.judge_model}</td>
                      <td className="small">v{j.judge_prompt_version}</td>
                      <td className="r">{j.uses ?? "—"}</td>
                      <td>
                        <Badge tone={TONE[j.status]}>{j.status}</Badge>
                      </td>
                      <td data-testid="judge-agreement">{f ? pctI(f.agreement, f.intervals?.agreement) : "—"}</td>
                      <td data-testid="judge-false-pass">{f ? pctI(f.false_pass, f.intervals?.false_pass) : "—"}</td>
                      <td>
                        {canManage && (
                          <Button variant="quiet" size="small" busy={busy === j.ref} onClick={() => sample(j)}>
                            Label a sample
                          </Button>
                        )}
                      </td>
                    </tr>
                    {open === j.ref && (
                      <tr data-testid="judge-detail">
                        <td colSpan={8}>
                          {!d ? (
                            <p className="muted small">Loading…</p>
                          ) : (
                            <div style={{ display: "grid", gap: 8, padding: "6px 0 12px" }}>
                              {f ? (
                                <FiguresLine
                                  f={f}
                                  label={
                                    f.source === "shipped" ? "Shipped with the library" : j.status === "provisional" ? "Provisional, too few labels" : "Your labels"
                                  }
                                />
                              ) : (
                                <span className="small muted">No labels yet.</span>
                              )}
                              {f && Object.keys(f.per_criterion ?? {}).length > 0 && (
                                <ul className="small" data-testid="judge-criteria">
                                  {Object.entries(f.per_criterion).map(([k, v]) => (
                                    <li key={k}>
                                      {k}: agreement {pctI(v.agreement, v.intervals?.agreement)} · kappa {withInterval(v.kappa, v.intervals?.kappa)} · false pass{" "}
                                      {pctI(v.false_pass, v.intervals?.false_pass)} · {v.n} labels
                                    </li>
                                  ))}
                                </ul>
                              )}
                              {d.label_tasks.length > 0 && (
                                <ul className="small" data-testid="judge-tasks">
                                  {d.label_tasks.map((t) => (
                                    <li key={t.id} data-task={t.id} data-status={t.status}>
                                      Sample of {t.n} from {new Date(t.created_at).toLocaleDateString()} ·{" "}
                                      {t.status === "needs_scoring"
                                        ? "no scored outputs to sample yet: run an eval with this judge first"
                                        : t.status === "sampling"
                                          ? "picking the sample…"
                                          : t.status}
                                      {canLabel && t.status === "open" && (
                                        <>
                                          {" "}
                                          · <Link href={`/evals/label/${t.id}`}>Label</Link>
                                        </>
                                      )}
                                    </li>
                                  ))}
                                </ul>
                              )}
                              {d.history.length > 1 && (
                                <details className="small">
                                  <summary>Earlier figures</summary>
                                  <ul>
                                    {d.history.slice(1).map((h, i) => (
                                      <li key={`${h.computed_at}-${i}`}>
                                        {h.computed_at ? new Date(h.computed_at).toLocaleDateString() : "—"}: <FiguresLine f={h} />
                                      </li>
                                    ))}
                                  </ul>
                                </details>
                              )}
                            </div>
                          )}
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
