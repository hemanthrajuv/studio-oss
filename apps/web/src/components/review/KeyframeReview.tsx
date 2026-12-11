// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./review.css";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { QuoteDialog } from "@/components/generation/QuoteDialog";
import { api } from "@/lib/api/client";
import type { Quote } from "@/lib/api/generation";
import { subjectPath, type GateState, type Review } from "@/lib/api/review";
import { CheckCard } from "./CheckCard";
import { AnimateGate } from "./GateNotice";
import { VerdictPanel } from "./VerdictPanel";

/**
 * The review side of the shot workspace for the keyframe in view: verdict (approve, reason chips, reject
 * and flag, history), the keyframe gate on Animate, the automatic check, and a link to the full review
 * page with frame comments and compare.
 */
/** What a pair quote answers (takes-and-edits' PairQuoted); typed here until the shared client is regenerated. */
interface PairQuoted {
  quote: Quote;
  pair: { id: string };
  started: boolean;
}

export function KeyframeReview({ projectId, keyframeId, onAnimate }: { projectId: string; keyframeId: string; onAnimate?: () => Promise<void> }) {
  const [review, setReview] = useState<Review | null>(null);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [started, setStarted] = useState(false);
  // Animate: a draft pair (takes A and B) from this keyframe. A free quote starts at once; otherwise the
  // quote dialog asks before spending. The gate and every other refusal come back as 409s shown inline.
  const animate = useCallback(async () => {
    setStarted(false);
    const r = await api.post<PairQuoted>(`/keyframes/${encodeURIComponent(keyframeId)}/pairs/quote`, { tier: "draft" });
    if (r.started) setStarted(true);
    else setQuote(r.quote);
  }, [keyframeId]);
  const load = useCallback(async () => {
    try {
      setReview(await api.get<Review>(`/review/keyframe/${encodeURIComponent(keyframeId)}`));
    } catch {
      setReview(null);
    }
  }, [keyframeId]);

  useEffect(() => {
    setReview(null);
    void load();
  }, [load]);

  if (!review) return <div aria-busy="true" />;
  const s = review.subject;
  const comments = (review.comments as { open?: number }).open ?? 0;
  return (
    <div className="rv-verdict" data-testid="keyframe-review">
      <VerdictPanel kind="keyframe" id={s.id} projectId={projectId} review={review} onChanged={() => void load()} />
      {review.gate && s.state === "ready" && (
        <AnimateGate gate={review.gate as unknown as GateState} label={s.label} onAnimate={onAnimate ?? (s.shot_id ? animate : undefined)} />
      )}
      {started && (
        <p className="small" role="status" data-testid="animate-started">
          Takes A and B are being made. They wait in the <Link href={`/p/${projectId}/review`}>review queue</Link> when ready.
        </p>
      )}
      <QuoteDialog
        quote={quote}
        onClose={() => setQuote(null)}
        onAccepted={() => {
          setQuote(null);
          setStarted(true);
        }}
      />
      <CheckCard kind="keyframe" id={s.id} projectId={projectId} isVideo={false} />
      <p className="small">
        <Link href={subjectPath(projectId, "keyframe", s.id)}>Open review</Link>
        <span className="muted"> · comments, drawing and compare{comments ? ` · ${comments} open` : ""}</span>
      </p>
    </div>
  );
}
