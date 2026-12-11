// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { api, ApiError } from "@/lib/api/client";
import { REASON_LABELS, when, type Flag, type Mark, type Review, type Verdict, type VerdictResult } from "@/lib/api/review";
import { useCan } from "@/lib/session/useCan";

let reasonsCache: { code: string; label: string }[] | null = null;

async function loadReasons(): Promise<{ code: string; label: string }[]> {
  if (!reasonsCache) reasonsCache = await api.get<{ code: string; label: string }[]>("/review/reasons");
  return reasonsCache;
}

/** "Needs a look": an upstream approval was replaced by a rejection after this output was made. */
export function NeedsLookBanner({ marks }: { marks: Mark[] }) {
  if (!marks.length) return null;
  return (
    <div className="rv-banner" role="status" data-testid="needs-look">
      <b>Needs a look.</b>{" "}
      {marks.map((m) => `${m.because_label ?? `the ${m.because_kind} it was made from`} was rejected after this was made`).join("; ")}.
      Nothing was changed or deleted.
    </div>
  );
}

/**
 * Approve or reject one output version: Approve in one click, or a reason chip and "Reject and flag"
 * (two clicks; "other" needs a note). Shows the current verdict, the history with each rejection's flag
 * and its lineage snapshot, and any "needs a look" marks.
 */
export function VerdictPanel({
  kind,
  id,
  projectId,
  review: given,
  onChanged,
  compact,
}: {
  kind: string;
  id: string;
  projectId: string;
  review?: Review | null;
  onChanged?: (r: VerdictResult) => void;
  compact?: boolean;
}) {
  const say = useToast();
  const canJudge = useCan("review.verdict", projectId);
  const [review, setReview] = useState<Review | null>(given ?? null);
  const [reasons, setReasons] = useState<{ code: string; label: string }[]>([]);
  const [reason, setReason] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void loadReasons().then(setReasons, () => setReasons(Object.entries(REASON_LABELS).map(([code, label]) => ({ code, label }))));
  }, []);

  useEffect(() => {
    if (given !== undefined) {
      setReview(given);
      return;
    }
    let live = true;
    api.get<Review>(`/review/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`).then(
      (r) => live && setReview(r),
      () => live && setReview(null),
    );
    return () => {
      live = false;
    };
  }, [kind, id, given]);

  const record = async (verdict: "approved" | "rejected") => {
    setError(null);
    if (verdict === "rejected" && reason === "other" && !note.trim()) {
      setError("Say what was wrong: a note is needed when the reason is “other”.");
      return;
    }
    setBusy(verdict);
    try {
      const body: Record<string, unknown> = { verdict, note: note.trim() };
      if (verdict === "rejected") body.reason = reason;
      const r = await api.post<VerdictResult>(`/review/${encodeURIComponent(kind)}/${encodeURIComponent(id)}/verdict`, body);
      say(verdict === "approved" ? "Approved." : "Rejected and flagged with everything that made it.");
      if (r.marked.length) say(`${r.marked.length} output${r.marked.length === 1 ? "" : "s"} made from it now need a look.`);
      setReason(null);
      setNote("");
      setEditing(false);
      const fresh = await api.get<Review>(`/review/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`);
      setReview(fresh);
      onChanged?.(r);
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : "Could not record the verdict.";
      setError(msg);
    } finally {
      setBusy(null);
    }
  };

  if (!review) return <div className="rv-verdict" aria-busy="true" />;
  const cur = review.current;
  const flags = new Map(review.flags.map((f) => [f.id, f]));
  const showForm = canJudge && (!cur || editing);
  const ready = review.subject.state === "ready";

  return (
    <div className="rv-verdict" data-testid="verdict-panel">
      <NeedsLookBanner marks={review.marks} />
      <div className="rv-current" data-testid="current-verdict">
        {cur ? (
          <>
            <Badge tone={cur.verdict === "approved" ? "stamp" : "bad"}>{cur.verdict}</Badge>
            {cur.reason_label && <span>“{cur.reason_label}”</span>}
            {cur.note && <span className="muted">· {cur.note}</span>}
            <span className="small muted">
              {cur.by?.name ? `${String(cur.by.name)} · ` : ""}
              {when(cur.created_at)}
            </span>
            {canJudge && !editing && (
              <Button size="small" variant="quiet" onClick={() => setEditing(true)}>
                Change verdict
              </Button>
            )}
          </>
        ) : (
          <span className="muted small">Not reviewed yet.</span>
        )}
      </div>

      {showForm && !ready && <p className="hint small">It can be reviewed once it has finished rendering.</p>}
      {showForm && ready && (
        <>
          <div className="row">
            <Button variant="stamp" onClick={() => void record("approved")} busy={busy === "approved"}>
              Approve
            </Button>
            <span className="muted small">or say what&rsquo;s wrong:</span>
          </div>
          <div className="rv-reasons" role="group" aria-label="Reason">
            {reasons.map((r) => (
              <button key={r.code} type="button" aria-pressed={reason === r.code} onClick={() => setReason(reason === r.code ? null : r.code)}>
                {r.label}
              </button>
            ))}
          </div>
          {(!compact || reason) && (
            <textarea
              aria-label="Note"
              rows={2}
              placeholder={reason === "other" ? "What was wrong? (needed for “other”)" : "What should it have been? (optional)"}
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          )}
          <div className="row">
            <Button onClick={() => void record("rejected")} disabled={!reason} busy={busy === "rejected"}>
              Reject and flag
            </Button>
            {editing && (
              <Button variant="quiet" onClick={() => (setEditing(false), setError(null))}>
                Keep the verdict
              </Button>
            )}
          </div>
          {error && (
            <p className="err" role="alert">
              {error}
            </p>
          )}
        </>
      )}

      {!compact && review.history.length > 0 && (
        <section aria-label="Verdict history">
          <h4 className="small muted" style={{ margin: "8px 0 4px" }}>
            History
          </h4>
          <ul className="rv-history" data-testid="verdict-history">
            {review.history.map((v) => (
              <HistoryRow key={v.id} v={v} flag={v.flag_id ? flags.get(v.flag_id) : undefined} />
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function HistoryRow({ v, flag }: { v: Verdict; flag?: Flag }) {
  const l = (flag?.lineage ?? {}) as Record<string, unknown>;
  return (
    <li className={v.verdict}>
      <b>{v.verdict === "approved" ? "Approved" : "Rejected"}</b>
      {v.reason_label && <> · “{v.reason_label}”</>}
      {v.note && <> · {v.note}</>}
      <div className="small muted">
        {v.by?.name ? `${String(v.by.name)} · ` : ""}
        {when(v.created_at)}
        {v.via && v.via !== "ui" ? ` · via ${v.via}` : ""}
      </div>
      {flag && (
        <details className="flag" data-testid="flag">
          <summary>Flagged · {flag.status} · lineage kept</summary>
          <dl>
            {l.prompt_sent !== undefined && (
              <>
                <dt>Prompt</dt>
                <dd>{String(l.prompt_sent ?? l.prompt_typed ?? "")}</dd>
              </>
            )}
            {flag.model && (
              <>
                <dt>Model</dt>
                <dd>
                  {flag.model}
                  {l.seed !== undefined && l.seed !== null ? ` · seed ${String(l.seed)}` : ""}
                </dd>
              </>
            )}
            {Array.isArray(l.presets) && l.presets.length > 0 && (
              <>
                <dt>Presets</dt>
                <dd>{(l.presets as Record<string, unknown>[]).map((p) => String(p.label ?? p.entry ?? p.key ?? "")).join(" · ")}</dd>
              </>
            )}
            {flag.trace_id && (
              <>
                <dt>Trace</dt>
                <dd className="small">
                  <a href={`/traces/${flag.trace_id}`} data-testid="flag-trace">
                    Open the full trace
                  </a>
                </dd>
              </>
            )}
          </dl>
        </details>
      )}
    </li>
  );
}
