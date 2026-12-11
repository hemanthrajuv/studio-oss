// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// A critique of one script version: the script with every located note marked beside its line, the
// critique's sections (prototype headings), the notes list (click → the line scrolls into view), the
// "not located" list, the rubric panel and the gaps table with "Keep open".

import { useEffect, useMemo, useRef, useState } from "react";
import { InstructionsIgnored } from "@/components/InstructionsIgnored";

import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import type { Critique, CritiqueNote, Gap, RubricScore, WorkVersion } from "@/lib/writing/api";
import { Prose, Screenplay, scrollToLine, type LineMark } from "./DocView";
import { FactsPanel } from "./Facts";
import { useReadAloud } from "./ReadAloud";
import { shortDate } from "./VersionStack";
import { useWriting } from "./WritingShell";

const KIND: Record<CritiqueNote["kind"], string> = {
  false: "Emotionally false",
  fix: "Fix",
  gap: "Gap",
  audit: "Fresh-mind audit",
};

function pct(x: number) {
  return `${Math.round(Math.max(0, Math.min(1, x)) * 100)}%`;
}

export function RubricPanel({ c }: { c: Critique }) {
  const scores: RubricScore[] = (c.data?.rubric_scores as RubricScore[] | undefined) ?? [];
  const pass = c.pass_mark ?? 0.7;
  return (
    <section data-testid="rubric">
      <h4>
        Story rubric · {c.rubric_id} v{c.rubric_version}
      </h4>
      <p className="hint">Pass mark {pass.toFixed(2)}</p>
      {c.score != null && (
        <p>
          <span className="total" data-testid="rubric-total">
            {c.score.toFixed(2)}
          </span>{" "}
          <b style={{ color: c.passed ? "var(--stamp)" : "var(--error)" }}>{c.passed ? "passes" : "below the pass mark"}</b>
        </p>
      )}
      <ul className="rubric">
        {scores.map((s) => (
          <li key={s.criterion_id} data-criterion={s.criterion_id}>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <span>{s.name ?? s.criterion_id}</span>
              <span className="mono">{s.score.toFixed(2)}</span>
            </div>
            <div className="bar" aria-hidden="true">
              <i style={{ width: pct(s.score) }} />
              <b style={{ left: pct(pass) }} />
            </div>
            <small>{s.reason}</small>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function CritiqueView({
  critiqueId,
  version,
  onFactsChanged,
}: {
  critiqueId: string;
  version: WorkVersion;
  onFactsChanged?: () => void;
}) {
  const { w, projectId } = useWriting();
  const say = useToast();
  const reader = useReadAloud();
  const [c, setC] = useState<Critique | null>(null);
  const [tab, setTab] = useState<"script" | "critique">("script");
  const [focus, setFocus] = useState<{ from: number; to: number } | null>(null);
  const [kept, setKept] = useState<Record<number, boolean>>({});
  const [factsTick, setFactsTick] = useState(0);
  const scriptRef = useRef<HTMLDivElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setC(null);
    w.getCritique(critiqueId)
      .then(setC)
      .catch((e) => say(e instanceof Error ? e.message : "Could not load the critique.", { bad: true }));
  }, [w, critiqueId, say]);

  const located = useMemo(() => (c?.notes ?? []).filter((n) => n.located && n.line_from != null), [c]);
  const unlocated = useMemo(() => (c?.notes ?? []).filter((n) => !n.located || n.line_from == null), [c]);

  const goTo = (n: CritiqueNote) => {
    if (n.line_from == null) return;
    const from = n.line_from;
    const to = n.line_to ?? from;
    setFocus({ from, to });
    const go = () => scrollToLine("s-", from);
    if (tab !== "script") {
      setTab("script");
      setTimeout(go, 60);
    } else go();
  };

  const marks = useMemo(() => {
    const m: Record<number, LineMark[]> = {};
    located.forEach((n, i) => {
      const line = n.line_from!;
      (m[line] ??= []).push({ label: String(i + 1), title: `${KIND[n.kind]}: ${n.issue}`, onClick: () => goTo(n) });
    });
    return m;
  }, [located]); // eslint-disable-line react-hooks/exhaustive-deps

  const keepOpen = async (i: number) => {
    if (!c) return;
    try {
      await w.keepOpen(c.id, i);
      setKept((k) => ({ ...k, [i]: true }));
      setFactsTick((t) => t + 1);
      say("Kept open on purpose. Later drafts and critiques leave it open.");
      onFactsChanged?.();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not keep it open.", { bad: true });
    }
  };

  if (!c) return <p className="muted">Loading the critique…</p>;
  const gaps: Gap[] = (c.data?.gaps as Gap[] | undefined) ?? [];

  return (
    <div className="desk no-left" data-testid="critique-view">
      <article className="page" aria-label="Critique" style={{ ["--tint" as string]: version.colour ? `var(--rev-${version.colour})` : undefined }}>
        <div className="page-head">
          <span>
            <b>Critique</b> · round {String(c.round).padStart(2, "0")} · of version {version.n} · {shortDate(c.created_at)}
          </span>
          <span className="page-tools">
            <div className="seg" role="tablist" aria-label="Critique view">
              <button role="tab" type="button" aria-selected={tab === "script"} onClick={() => setTab("script")}>
                Notes on the script
              </button>
              <button role="tab" type="button" aria-selected={tab === "critique"} onClick={() => setTab("critique")}>
                Critique
              </button>
            </div>
            <Button
              size="small"
              variant="quiet"
              onClick={() =>
                tab === "critique"
                  ? reader.listen({ projectId, docType: "critique", docId: c.id, root: bodyRef.current })
                  : reader.listen({ projectId, docType: "version", docId: version.id, root: scriptRef.current })
              }
            >
              ▶ Listen
            </Button>
          </span>
        </div>
        <InstructionsIgnored jobId={typeof c.lineage?.job_id === "string" ? c.lineage.job_id : null} />
        {tab === "script" ? (
          <Screenplay ref={scriptRef} body={version.body} idPrefix="s-" marks={marks} focus={focus} />
        ) : (
          <>
            <Prose ref={bodyRef} body={c.body_md} idPrefix="c-" />
            {gaps.length > 0 && (
              <div className="prose" data-testid="gaps">
                <h3>Gaps a viewer is left with</h3>
                <div className="table">
                  <table className="gaps">
                    <thead>
                      <tr>
                        <th>Question</th>
                        <th>Where</th>
                        <th>Open on purpose, or the fill</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {gaps.map((g, i) => (
                        <tr key={i} data-gap={i}>
                          <td>{g.question}</td>
                          <td>{g.where}</td>
                          <td>
                            {g.open_on_purpose ? (
                              <>
                                <b>Open on purpose.</b> {g.what_openness_does}
                              </>
                            ) : (
                              <>
                                <b>Gap.</b> {g.fill}
                              </>
                            )}
                          </td>
                          <td>
                            {g.kept_fact_id || kept[i] ? (
                              <span className="pill stamp">kept open</span>
                            ) : (
                              <Button size="small" onClick={() => keepOpen(i)} title="Keep this question open on purpose as a story fact">
                                Keep open
                              </Button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </>
        )}
      </article>
      <aside className="wr-margin">
        <RubricPanel c={c} />
        <section data-testid="critique-notes">
          <h4>Notes on lines · {located.length}</h4>
          <ol className="notes">
            {located.map((n, i) => (
              <li
                key={n.id}
                className="cnote"
                data-note={n.id}
                data-line={n.line_from ?? undefined}
                role="button"
                tabIndex={0}
                onClick={() => goTo(n)}
                onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), goTo(n))}
              >
                <span className="kind">
                  {i + 1} · {KIND[n.kind]}
                  {n.criterion_id ? ` · ${n.criterion_id}` : ""}
                </span>
                <br />
                <span className="q">“{n.quote}”</span> {n.issue}
                {n.fix && <small>Fix: {n.fix}</small>}
              </li>
            ))}
          </ol>
        </section>
        {unlocated.length > 0 && (
          <section data-testid="not-located">
            <h4>Not located · {unlocated.length}</h4>
            <p className="hint">The quote was not found in this version, so these notes are not tied to a line.</p>
            <ul className="notes">
              {unlocated.map((n) => (
                <li key={n.id}>
                  <span className="kind">{KIND[n.kind]}</span>
                  <br />
                  <span className="q">“{n.quote}”</span> {n.issue}
                  {n.fix && <small>Fix: {n.fix}</small>}
                </li>
              ))}
            </ul>
          </section>
        )}
        <FactsPanel refreshKey={factsTick} />
      </aside>
    </div>
  );
}
