// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./learning.css";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { JobProgress } from "@/components/JobProgress";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import { enc, type ClusterDetail, type Stage } from "@/lib/api/learning";
import { when } from "@/lib/projects";
import { useCan } from "@/lib/session/useCan";

const STEPS: { stage: Stage; title: string; sub: (c: ClusterDetail) => string }[] = [
  { stage: "flagged", title: "Flagged", sub: (c) => `${c.count} ${c.count === 1 ? "output" : "outputs"}` },
  { stage: "suggested", title: "Fix suggested", sub: () => "by the copilot" },
  { stage: "candidate", title: "Candidate prompt", sub: () => "new version" },
  { stage: "evaluated", title: "Eval", sub: () => "beats live?" },
  { stage: "live", title: "Live", sub: (c) => (c.live_at ? `${c.flags_since_live} flags since` : "after sign-off") },
];
const ORDER: Stage[] = STEPS.map((s) => s.stage);

/** Screen 13, detail: stage steps, examples, the suggestion with cited entries, the proposed text, Create candidate, flags. */
export function ClusterPage({ clusterId }: { clusterId: string }) {
  const router = useRouter();
  const say = useToast();
  const canEdit = useCan("prompts.edit");
  const [c, setC] = useState<ClusterDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [job, setJob] = useState<string | null>(null);
  const [text, setText] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const d = await api.get<ClusterDetail>(`/feedback/clusters/${enc(clusterId)}`);
      setC(d);
      setText((t) => t ?? (d.suggestion && !d.suggestion.hidden ? d.suggestion.proposed_text : null));
    } catch (e) {
      setErr(
        e instanceof ApiError && e.status === 403
          ? "Feedback is for the production team."
          : e instanceof ApiError && e.status === 404
            ? "This group does not exist or holds nothing you may see."
            : String((e as Error).message ?? e),
      );
    }
  }, [clusterId]);

  useEffect(() => {
    void load();
  }, [load]);

  if (err || !c)
    return (
      <WorkspaceShell>
        <div className="wide">
          {err ? <EmptyState action={<Link className="btn" href="/feedback">Feedback</Link>}>{err}</EmptyState> : <p className="muted">Loading…</p>}
        </div>
      </WorkspaceShell>
    );

  const at = ORDER.indexOf(c.stage);
  const total = c.week_share > 0 ? Math.round(c.this_week / c.week_share) : c.this_week;
  const sug = c.suggestion;
  const visible = sug && !sug.hidden ? sug : null;

  const suggest = async () => {
    setRefusal(null);
    try {
      const r = await api.post<{ job_id: string }>(`/feedback/clusters/${enc(c.id)}/suggest`);
      setJob(r.job_id);
    } catch (e) {
      setRefusal(e instanceof Error ? e.message : "Could not ask for a suggestion.");
    }
  };

  const create = async () => {
    setBusy(true);
    setRefusal(null);
    try {
      const unchanged = visible && text === visible.proposed_text;
      const body = unchanged ? {} : { text: text ?? "", why: `Fix for “${c.reason_label}” rejections.` };
      const v = await api.post<{ version_id: string; label: string }>(`/feedback/clusters/${enc(c.id)}/candidate`, body);
      say(`Candidate v${v.label} created. Test it with an eval before it goes live.`);
      router.push(`/prompts/${enc(c.prompt_key ?? "")}?v=${enc(v.version_id)}`);
    } catch (e) {
      setRefusal(e instanceof Error ? e.message : "Could not create the candidate.");
      setBusy(false);
    }
  };

  return (
    <WorkspaceShell>
      <div className="wide">
        <div className="card pad" data-testid="cluster-page">
          <div className="page-head">
            <span>
              <Link href="/feedback">Feedback</Link> / <b>{c.reason_label}</b>
              {c.prompt_key && (
                <>
                  {" "}
                  · <Link className="mono" href={`/prompts/${enc(c.prompt_key)}`}>{c.prompt_key}</Link>
                </>
              )}
            </span>
            <span className="small muted" data-testid="cluster-week">
              {c.this_week} of {total} rejections this week
            </span>
          </div>

          <div className="ll-steps" data-testid="cluster-steps">
            {STEPS.map((s, i) => (
              <div key={s.stage} className={i < at || (i === at && s.stage === "live") ? "done" : i === at ? "now" : undefined} data-stage={s.stage}>
                <b>{s.title}</b>
                {s.sub(c)}
              </div>
            ))}
          </div>

          {c.examples.length > 0 && (
            <div className="ll-thumbs" data-testid="cluster-examples">
              {c.examples.map((x) => (
                <Link key={`${x.kind}:${x.id}`} href={`/p/${x.project_id}/review/${x.kind}/${x.id}`} title={x.label}>
                  {x.media_url ? (
                    x.is_video ? (
                      <video src={x.media_url} muted preload="metadata" aria-label={x.label} />
                    ) : (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={x.media_url} alt={x.label} />
                    )
                  ) : (
                    <span className="none">{x.label}</span>
                  )}
                </Link>
              ))}
            </div>
          )}

          {visible ? (
            <div className="ll-suggest" data-testid="suggestion">
              <h4>Copilot suggestion</h4>
              <p className="why">{visible.explanation}</p>
              {visible.entries.length > 0 && (
                <p className="small" data-testid="suggestion-entries">
                  From the craft index:{" "}
                  {visible.entries.map((e, i) => (
                    <span key={e.entry_id}>
                      {i > 0 && " · "}
                      <Link href={`/packs/${enc(e.pack)}/${enc(e.entry_id)}`}>{e.title}</Link>
                    </span>
                  ))}
                </p>
              )}
            </div>
          ) : sug?.hidden ? (
            <p className="hint" data-testid="suggestion-hidden">
              {sug.detail}
            </p>
          ) : null}

          {canEdit && c.prompt_key && !job && (c.stage === "flagged" || c.stage === "suggested") && (
            <p>
              <Button variant={visible ? "quiet" : "default"} onClick={suggest}>
                {visible || sug?.hidden ? "Ask for a new suggestion" : "Suggest a fix"}
              </Button>
            </p>
          )}
          {job && (
            <JobProgress
              jobId={job}
              title="Suggesting a fix"
              onDone={async (state) => {
                setJob(null);
                setText(null);
                await load();
                if (state !== "succeeded") setRefusal("The suggestion did not finish. Try again.");
              }}
            />
          )}

          {c.candidate_version_id && c.prompt_key ? (
            <p data-testid="cluster-candidate">
              Candidate made from this group:{" "}
              <Link href={`/prompts/${enc(c.prompt_key)}?v=${enc(c.candidate_version_id)}`}>open it in the prompt library</Link>
              {c.stage === "live" && c.live_at && <> · live since {when(c.live_at)}, {c.flags_since_live} flags since</>}
            </p>
          ) : (
            canEdit &&
            c.prompt_key &&
            (visible || sug?.hidden || c.stage !== "flagged") && (
              <div className="ll-proposed" data-testid="proposed">
                <b>Proposed {c.prompt_key}</b>
                <label className="sr-only" htmlFor="proposed-text">
                  Proposed prompt text
                </label>
                <textarea
                  id="proposed-text"
                  value={text ?? ""}
                  placeholder="Write the new prompt text"
                  onChange={(e) => setText(e.target.value)}
                />
                <p>
                  <Button variant="primary" busy={busy} disabled={!text?.trim()} onClick={create}>
                    Create candidate and test it
                  </Button>
                </p>
              </div>
            )
          )}
          {!c.prompt_key && <p className="hint">No prompt was recorded for these outputs, so there is no prompt to fix here.</p>}
          {refusal && (
            <p className="err" role="alert">
              {refusal}
            </p>
          )}

          <h3>Flags</h3>
          <ul className="ll-flags" data-testid="cluster-flags">
            {c.flags.map((f) => (
              <li key={f.id}>
                <p>{f.note || <span className="muted">No note.</span>}</p>
                <small>
                  {f.by?.name ?? "Someone"} · {when(f.created_at)} · {f.subject.kind}{" "}
                  <Link href={`/p/${f.subject.project_id}/review/${f.subject.kind}/${f.subject.id}`}>{f.subject.id.slice(0, 8)}</Link>
                  {f.model && <> · {f.model}</>}
                  {f.trace_id && (
                    <>
                      {" "}
                      · <Link href={`/traces/${f.trace_id}`}>trace</Link>
                    </>
                  )}
                  {f.after_live && " · after the fix went live"}
                </small>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </WorkspaceShell>
  );
}
