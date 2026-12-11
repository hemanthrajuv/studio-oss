// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./learning.css";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { api } from "@/lib/api/client";
import { enc, pct, type EvalSet, type ShotPick } from "@/lib/api/learning";
import { useCan } from "@/lib/session/useCan";

/**
 * learning-loop on the take page (3.4, 6.6, 7.2): "Open the full trace", "Model pick for this shot" and
 * "Save as test case". Each shows only with its permission; the lineage carries trace_id only for the team.
 */
export function TakeLearning({ shotId, kind, subjectId, traceId }: { shotId: string; kind: "take" | "keyframe"; subjectId: string; traceId?: string | null }) {
  const canLearn = useCan("learning.view");
  const canTrace = useCan("traces.view");
  const canCase = useCan("evals.manage");
  const [pick, setPick] = useState<ShotPick | null>(null);

  useEffect(() => {
    if (!canLearn) return;
    api.get<ShotPick>(`/model-picks/for-shot/${enc(shotId)}?kind=${kind === "take" ? "video" : "image"}`).then(setPick, () => setPick(null));
  }, [canLearn, shotId, kind]);

  if (!canLearn && !canTrace) return null;
  return (
    <section data-testid="take-learning">
      {canTrace && traceId && (
        <p className="small">
          <Link href={`/traces/${traceId}`} data-testid="open-trace">
            Open the full trace
          </Link>
        </p>
      )}
      {pick && (
        <div data-testid="shot-model-pick">
          <h4>Model pick for this shot</h4>
          {pick.suggested ? (
            <p className="small">
              <b>{pick.suggested.label || pick.suggested.model_id}</b> for {pick.scenario.label}
              {pick.suggested.blended != null && <> · score {pick.suggested.blended.toFixed(2)}</>}
              {pick.suggested.approval_rate != null && <> · {pct(pick.suggested.approval_rate)} approved</>}{" "}
              · <Link href={pick.ranking_url}>see the ranking</Link>
            </p>
          ) : (
            <p className="hint">No model fits this shot yet.</p>
          )}
          {pick.skipped_above.length > 0 && (
            <p className="hint small">
              Skipped: {pick.skipped_above.map((s) => `${s.model_id} (${s.reason})`).join("; ")}
            </p>
          )}
        </div>
      )}
      {canCase && <SaveAsCase kind={kind} subjectId={subjectId} />}
    </section>
  );
}

function SaveAsCase({ kind, subjectId }: { kind: string; subjectId: string }) {
  const say = useToast();
  const [open, setOpen] = useState(false);
  const [sets, setSets] = useState<EvalSet[] | null>(null);
  const [target, setTarget] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!open || sets) return;
    api.get<EvalSet[]>("/eval-sets").then(
      (s) => {
        const own = s.filter((x) => !x.read_only);
        setSets(own);
        setTarget(own[0]?.id ?? "new");
      },
      () => setSets([]),
    );
  }, [open, sets]);

  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      let ref = target;
      if (ref === "new" || !ref) {
        const made = await api.post<{ id: string }>("/eval-sets", { name: name.trim() || "Saved from review" });
        ref = made.id;
      }
      await api.post(`/eval-sets/${enc(ref)}/cases`, { from_kind: kind, from_id: subjectId });
      say("Saved as a test case with its inputs and current verdict.");
      setOpen(false);
      setSets(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not save the case.");
    } finally {
      setBusy(false);
    }
  };

  if (!open)
    return (
      <p>
        <Button size="small" variant="quiet" onClick={() => setOpen(true)}>
          Save as test case
        </Button>
      </p>
    );
  return (
    <div data-testid="save-case" style={{ display: "grid", gap: 8 }}>
      <label className="small">
        Eval set{" "}
        <select aria-label="Eval set" value={target} onChange={(e) => setTarget(e.target.value)}>
          {(sets ?? []).map((s) => (
            <option key={s.id} value={s.id}>
              {s.name} · {s.cases}
            </option>
          ))}
          <option value="new">New set…</option>
        </select>
      </label>
      {target === "new" && (
        <input aria-label="New set name" placeholder="Set name" value={name} onChange={(e) => setName(e.target.value)} />
      )}
      <div className="row">
        <Button size="small" variant="primary" busy={busy} onClick={save}>
          Save case
        </Button>
        <Button size="small" variant="quiet" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </div>
      {err && (
        <p className="err small" role="alert">
          {err}
        </p>
      )}
    </div>
  );
}
