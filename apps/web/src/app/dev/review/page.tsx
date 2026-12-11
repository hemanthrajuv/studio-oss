// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useMemo, useRef } from "react";
import { CommentLayer, type CommentSource, type NewComment, type Thread } from "@/components/review/CommentLayer";
import { CompareViewer } from "@/components/review/CompareViewer";

// Fixture page for the review components (review-and-approval 4.2, 5.3): the compare viewer and the comment
// layer on two short generated clips (public/dev/review, 24 fps: 3.0 s and 2.0 s), no API needed. The
// comment layer keeps its comments in memory here; the review pages use the same component with the API.

const A = { label: "Take A · 3.0 s", src: "/dev/review/take-a.webm", isVideo: true, fps: 24, duration: 3 };
const B = { label: "Take B · 2.0 s", src: "/dev/review/take-b.webm", isVideo: true, fps: 24, duration: 2 };

function useMemorySource(): CommentSource {
  const store = useRef<Thread[]>([]);
  return useMemo<CommentSource>(
    () => ({
      key: "memory",
      canComment: true,
      load: async () => ({ open: store.current.filter((c) => !c.resolved_at), resolved: store.current.filter((c) => c.resolved_at) }),
      create: async (c: NewComment) => {
        const t: Thread = { ...c, id: crypto.randomUUID(), author: "You", created_at: new Date().toISOString(), drawing: c.drawing as unknown as Record<string, unknown>[] | null, replies: [], resolved_at: null };
        if (c.parent_id) store.current.find((x) => x.id === c.parent_id)?.replies.push(t);
        else store.current.push(t);
      },
      resolve: async (id, resolved) => {
        const t = store.current.find((x) => x.id === id);
        if (t) t.resolved_at = resolved ? new Date().toISOString() : null;
      },
    }),
    [],
  );
}

export default function DevReviewPage() {
  const source = useMemorySource();
  return (
    <main className="wide" style={{ padding: "24px 20px" }}>
      <h1 className="big">Review components</h1>
      <section aria-label="Compare fixture" style={{ marginBottom: 36 }}>
        <h2 className="sec">Compare</h2>
        <CompareViewer a={A} b={B} diff={[{ field: "seed", a: 1234, b: 1235 }]} />
      </section>
      <section aria-label="Comment fixture">
        <h2 className="sec">Comments on a take</h2>
        <div style={{ maxWidth: 760 }}>
          <CommentLayer source={source} src={A.src} isVideo fps={24} alt="Take A" caption="FIXTURE · TAKE A" />
        </div>
      </section>
    </main>
  );
}
