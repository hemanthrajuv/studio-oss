// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "../learning/learning.css";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { useMediaUrl } from "@/components/takes/api";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import type { LabelItem, LabelResult, LabelTask } from "@/lib/api/evals";

type Mark = boolean | null; // pass, fail, not marked yet

/** Inputs are shown as plain text: strings as they are, anything else as compact JSON. */
const show = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v));

/**
 * `/evals/label/[taskId]` (evals-and-arena 4.5): one output at a time, blind. The item carries no judge result and
 * no one else's labels; the judge's verdict on the item comes back only with the submitted label and is shown then.
 * Keys: 1-9 mark a criterion (pass, then fail, then pass…), Y and N set the overall verdict, Enter submits, and
 * Enter again goes to the next item.
 */
export function LabelPage({ taskId }: { taskId: string }) {
  const [task, setTask] = useState<LabelTask | null>(null);
  const [item, setItem] = useState<LabelItem | null | undefined>(undefined); // undefined loading, null all done
  const [marks, setMarks] = useState<Record<string, Mark>>({});
  const [overall, setOverall] = useState<Mark>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [denied, setDenied] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<LabelResult | null>(null);
  const media = useMediaUrl(item?.output.media_id);
  const shownAt = useRef(Date.now());

  const seq = useRef(0);
  const shownId = useRef<string | null>(null);
  const next = useCallback(async () => {
    const mine = ++seq.current;
    const [t, it] = await Promise.all([
      api.get<LabelTask>(`/label-tasks/${encodeURIComponent(taskId)}`),
      api.get<LabelItem | undefined>(`/label-tasks/${encodeURIComponent(taskId)}/next`),
    ]);
    if (mine !== seq.current) return; // a newer load is on its way: never let an older answer wipe marks
    setTask(t);
    setItem(it ?? null);
    setResult(null);
    setError(null);
    if (it && it.item_id === shownId.current) return; // the same item again: keep what was already marked
    shownId.current = it?.item_id ?? null;
    setMarks(Object.fromEntries((it?.criteria ?? []).map((c) => [c.key, null])));
    setOverall(null);
    setNote("");
    shownAt.current = Date.now();
  }, [taskId]);

  useEffect(() => {
    next().catch((e) =>
      setDenied(
        e instanceof ApiError && e.status === 403
          ? "Labelling is for the production team."
          : e instanceof ApiError && e.status === 404
            ? "There is no such label task."
            : String((e as Error).message ?? e),
      ),
    );
  }, [next]);

  const ready = item != null && item.criteria.every((c) => marks[c.key] != null) && overall != null;

  const submit = useCallback(async () => {
    if (!item || !ready || busy || result) return;
    setBusy(true);
    try {
      const r = await api.post<LabelResult>(`/label-tasks/${encodeURIComponent(taskId)}/items/${encodeURIComponent(item.item_id)}/label`, {
        criteria: marks,
        overall,
        note: note.trim() || undefined,
        seconds: Math.round((Date.now() - shownAt.current) / 1000),
      });
      setResult(r);
      setTask((t) => (t ? { ...t, labelled_by_me: (t.labelled_by_me ?? 0) + 1 } : t));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save the label.");
    } finally {
      setBusy(false);
    }
  }, [item, ready, busy, result, taskId, marks, overall, note]);

  const toggle = useCallback((key: string) => setMarks((m) => ({ ...m, [key]: m[key] === true ? false : true })), []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (el && (el.tagName === "TEXTAREA" || el.tagName === "INPUT" || el.isContentEditable)) return; // typing a note
      if (e.metaKey || e.ctrlKey || e.altKey || !item) return;
      if (result) {
        if (e.key === "Enter") {
          e.preventDefault();
          void next();
        }
        return;
      }
      const n = Number(e.key);
      if (Number.isInteger(n) && n >= 1 && n <= item.criteria.length) {
        e.preventDefault();
        toggle(item.criteria[n - 1].key);
      } else if (e.key === "y" || e.key === "Y") {
        setOverall(true);
      } else if (e.key === "n" || e.key === "N") {
        setOverall(false);
      } else if (e.key === "Enter") {
        e.preventDefault();
        void submit();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [item, result, toggle, submit, next]);

  return (
    <WorkspaceShell>
      <div className="wide">
        <p className="small">
          <Link href="/evals?tab=judges">Evals › Judges</Link>
        </p>
        <h1 className="big">Label outputs</h1>
        {denied ? (
          <EmptyState>{denied}</EmptyState>
        ) : !task || item === undefined ? (
          <p className="muted">Loading…</p>
        ) : (
          <>
            <p className="lede2">
              {task.rubric_key} v{task.rubric_label}: mark each criterion as you see it, then the overall verdict. You see the AI judge’s
              verdict only after you submit, and never anyone else’s labels.
            </p>
            <p className="small" data-testid="label-progress">
              You have labelled {task.labelled_by_me ?? 0} of {task.items ?? task.n}
            </p>
            {item === null ? (
              <EmptyState>
                <span data-testid="label-done">
                  You have labelled every item in this sample. <Link href="/evals?tab=judges">Back to the judges</Link>
                </span>
              </EmptyState>
            ) : (
              <div className="ll-cols" data-testid="label-item" data-item={item.item_id}>
                <section>
                  <div className="card pad">
                    {!media ? (
                      <p className="muted small">Loading the output…</p>
                    ) : item.output.kind === "take" ? (
                      <video
                        src={media}
                        controls
                        loop
                        muted
                        playsInline
                        style={{ width: "100%" }}
                        data-testid="label-output"
                      />
                    ) : (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={media} alt="The output to label" style={{ width: "100%" }} data-testid="label-output" />
                    )}
                    <p className="small muted">
                      Item {item.position} of {item.n}
                    </p>
                  </div>
                  {Object.keys(item.inputs).length > 0 && (
                    <div className="card pad" data-testid="label-inputs">
                      <h3>What it was asked for</h3>
                      <dl className="small">
                        {Object.entries(item.inputs).map(([k, v]) => (
                          <div
                            key={k}
                            style={{
                              display: "grid",
                              gridTemplateColumns: "120px 1fr",
                              gap: 8,
                            }}
                          >
                            <dt className="muted">{k}</dt>
                            <dd style={{ margin: 0 }}>{show(v)}</dd>
                          </div>
                        ))}
                      </dl>
                    </div>
                  )}
                </section>
                <section className="card pad">
                  <ul className="ll-crit" data-testid="label-criteria">
                    {item.criteria.map((c, i) => (
                      <li key={c.key} data-criterion={c.key} data-mark={marks[c.key] == null ? "" : marks[c.key] ? "pass" : "fail"}>
                        <span>
                          <kbd>{i + 1}</kbd> {c.label}
                          <br />
                          <small>{c.question}</small>
                        </span>
                        <span role="group" aria-label={c.label} className="row" style={{ gap: 4 }}>
                          <Button
                            size="small"
                            variant={marks[c.key] === true ? "primary" : "quiet"}
                            aria-pressed={marks[c.key] === true}
                            onClick={() => setMarks((m) => ({ ...m, [c.key]: true }))}
                          >
                            Pass
                          </Button>
                          <Button
                            size="small"
                            variant={marks[c.key] === false ? "primary" : "quiet"}
                            aria-pressed={marks[c.key] === false}
                            onClick={() => setMarks((m) => ({ ...m, [c.key]: false }))}
                          >
                            Fail
                          </Button>
                        </span>
                      </li>
                    ))}
                  </ul>
                  <div role="group" aria-label="Overall" className="row" style={{ gap: 6, margin: "14px 0" }}>
                    <b>Overall</b>
                    <Button
                      size="small"
                      variant={overall === true ? "primary" : "quiet"}
                      aria-pressed={overall === true}
                      onClick={() => setOverall(true)}
                    >
                      <kbd>Y</kbd> Good enough
                    </Button>
                    <Button
                      size="small"
                      variant={overall === false ? "primary" : "quiet"}
                      aria-pressed={overall === false}
                      onClick={() => setOverall(false)}
                    >
                      <kbd>N</kbd> Not good enough
                    </Button>
                  </div>
                  <label className="small">
                    Note (optional)
                    <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} style={{ width: "100%" }} maxLength={2000} />
                  </label>
                  {error && (
                    <p className="err" role="alert">
                      {error}
                    </p>
                  )}
                  {result ? (
                    <div className="card pad" data-testid="label-saved" style={{ marginTop: 10 }}>
                      <p style={{ marginTop: 0 }}>
                        Saved. The AI judge {result.judge.passed == null ? "has no verdict on it" : result.judge.passed ? "passed it" : "failed it"}
                        {result.judge.score != null && ` (score ${result.judge.score.toFixed(2)})`}.
                      </p>
                      <Button variant="primary" onClick={() => void next()}>
                        {result.remaining > 0 ? "Next item" : "Finish"} <kbd>Enter</kbd>
                      </Button>
                    </div>
                  ) : (
                  <div className="row" style={{ marginTop: 10 }}>
                    <Button variant="primary" busy={busy} disabled={!ready} onClick={() => void submit()}>
                      Submit <kbd>Enter</kbd>
                    </Button>
                  </div>
                  )}
                  <p className="small muted">Keys: 1–{item.criteria.length} mark a criterion, Y or N the overall verdict, Enter submits.</p>
                </section>
              </div>
            )}
          </>
        )}
      </div>
    </WorkspaceShell>
  );
}
