// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "../learning/learning.css";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import { BOTH_BAD_REASONS, type Battle, type Choice, type PoolRow, type Reveal } from "@/lib/api/evals";

const CHOSE: Record<Choice, string> = {
  left: "Left",
  right: "Right",
  skip: "Skipped",
  both_bad: "Both bad",
};

const show = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v));

/**
 * `/arena/vote?pool=` (evals-and-arena 5.5): one battle at a time. Before the vote the page holds only the input and
 * two blind media URLs: no names, versions, models or scores (it never loads the pool detail, which names contenders).
 * Keys: 1 left, 2 right, S skip, B both bad (then pick a reason and Enter), Space plays both videos, Enter next.
 */
export function VotePage({ poolId }: { poolId: string }) {
  const [pool, setPool] = useState<PoolRow | null>(null);
  const [battle, setBattle] = useState<Battle | null | undefined>(undefined); // undefined loading, null none left
  const [reveal, setReveal] = useState<Reveal | null>(null);
  const [bothBad, setBothBad] = useState(false);
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [denied, setDenied] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [playing, setPlaying] = useState(false);
  const shownAt = useRef(Date.now());
  const left = useRef<HTMLVideoElement>(null);
  const right = useRef<HTMLVideoElement>(null);

  const loadPool = useCallback(
    () => api.get<PoolRow[]>("/arena/pools").then((ps) => setPool(ps.find((p) => p.id === poolId) ?? null)),
    [poolId],
  );

  const seq = useRef(0);
  const next = useCallback(async () => {
    const mine = ++seq.current;
    // drop the voted battle at once: no key press may vote on it again while the next one loads
    setBattle((b) => (b ? undefined : b));
    setReveal(null);
    setBothBad(false);
    setReason("");
    setNote("");
    setError(null);
    setPlaying(false);
    const b = await api.get<Battle | undefined>(`/arena/next?pool=${encodeURIComponent(poolId)}`);
    if (mine !== seq.current) return; // an older answer must not replace a newer battle or wipe a choice
    setBattle(b ?? null);
    shownAt.current = Date.now();
    await loadPool();
  }, [poolId, loadPool]);

  useEffect(() => {
    next().catch((e) =>
      setDenied(e instanceof ApiError && e.status === 403 ? "The arena is for the production team." : String((e as Error).message ?? e)),
    );
  }, [next]);

  // a new pool makes its blind copies first: keep asking until battles appear
  useEffect(() => {
    if (battle !== null || pool?.status !== "preparing") return;
    const t = setTimeout(() => void next().catch(() => undefined), 2000);
    return () => clearTimeout(t);
  }, [battle, pool, next]);

  const vote = useCallback(
    async (choice: Choice) => {
      if (!battle || reveal || busy) return;
      if (choice === "both_bad" && !reason) {
        setBothBad(true);
        return;
      }
      setBusy(true);
      setError(null);
      let shown: Reveal | null = null;
      try {
        // the vote's answer is the reveal: who made each side and how everyone voted so far
        shown = await api.post<Reveal>(`/arena/battles/${battle.battle_id}/vote`, {
          choice,
          reason_code: choice === "both_bad" ? reason : undefined,
          note: note.trim() || undefined,
          seconds: Math.round((Date.now() - shownAt.current) / 1000),
        });
      } catch (e) {
        if (!(e instanceof ApiError && e.status === 409)) {
          setError(e instanceof Error ? e.message : "Could not save the vote.");
          setBusy(false);
          return;
        }
        // already voted (another tab): show what was recorded
      }
      try {
        left.current?.pause();
        right.current?.pause();
        setReveal(shown ?? (await api.get<Reveal>(`/arena/battles/${battle.battle_id}`)));
        await loadPool();
      } finally {
        setBusy(false);
      }
    },
    [battle, reveal, busy, reason, note, loadPool],
  );

  // both videos play, pause and seek together
  const togglePlay = useCallback(() => {
    const a = left.current;
    const b = right.current;
    if (!a || !b) return;
    if (a.paused) {
      b.currentTime = a.currentTime;
      void a.play();
      void b.play();
      setPlaying(true);
    } else {
      a.pause();
      b.pause();
      setPlaying(false);
    }
  }, []);
  const restart = () => {
    if (left.current && right.current) left.current.currentTime = right.current.currentTime = 0;
  };
  const keepInStep = () => {
    const a = left.current;
    const b = right.current;
    if (a && b && Math.abs(a.currentTime - b.currentTime) > 0.08) b.currentTime = a.currentTime;
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (el && (el.tagName === "TEXTAREA" || el.tagName === "INPUT" || el.tagName === "SELECT")) {
        if (e.key === "Enter" && el.tagName !== "TEXTAREA" && bothBad && reason) {
          e.preventDefault();
          void vote("both_bad");
        }
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const k = e.key.toLowerCase();
      if (reveal) {
        if (k === "enter" || k === "n") {
          e.preventDefault();
          void next();
        }
        return;
      }
      if (k === "1") void vote("left");
      else if (k === "2") void vote("right");
      else if (k === "s") void vote("skip");
      else if (k === "b") setBothBad(true);
      else if (k === " " && battle?.media_kind === "video") {
        e.preventDefault();
        togglePlay();
      } else if (k === "enter" && bothBad && reason) {
        e.preventDefault();
        void vote("both_bad");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [reveal, bothBad, reason, battle, vote, next, togglePlay]);

  const side = (s: "left" | "right") => {
    if (!battle) return null;
    const src = battle.media[s];
    const label = s === "left" ? "Left" : "Right";
    const named = reveal ? reveal[s].display_name : null;
    const won = reveal && reveal.my_vote.choice === s;
    return (
      <figure
        className="card pad"
        data-testid={`side-${s}`}
        style={{
          margin: 0,
          outline: won ? "2px solid var(--stamp)" : undefined,
        }}
      >
        {battle.media_kind === "video" ? (
          <video
            ref={s === "left" ? left : right}
            src={src}
            muted
            loop
            playsInline
            preload="auto"
            onTimeUpdate={s === "left" ? keepInStep : undefined}
            style={{ width: "100%", display: "block" }}
          />
        ) : (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={src} alt={`${label} output`} style={{ width: "100%", display: "block" }} />
        )}
        <figcaption className="row" style={{ justifyContent: "space-between", marginTop: 8 }}>
          <b>
            <kbd>{s === "left" ? "1" : "2"}</kbd> {label}
          </b>
          {named && (
            <span data-testid={`reveal-${s}`} className="small">
              {named}
            </span>
          )}
        </figcaption>
      </figure>
    );
  };

  return (
    <WorkspaceShell>
      <div className="wide">
        <p className="small">
          <Link href="/arena">Arena</Link>
          {pool && (
            <>
              {" "}
              › <Link href={`/arena/${encodeURIComponent(poolId)}`}>{pool.title}</Link>
            </>
          )}
        </p>
        <h1 className="big">Which is better?</h1>
        {denied ? (
          <EmptyState>{denied}</EmptyState>
        ) : battle === undefined ? (
          <p className="muted">Loading…</p>
        ) : battle === null && pool?.status === "preparing" ? (
          <p className="muted" data-testid="pool-preparing">
            Preparing blind copies of the outputs…
          </p>
        ) : battle === null ? (
          <EmptyState>
            <span data-testid="no-battles">
              Nothing left for you to vote on here. <Link href={`/arena/${encodeURIComponent(poolId)}`}>See the results</Link>
            </span>
          </EmptyState>
        ) : (
          <div data-testid="battle" data-battle={battle.battle_id}>
            <p className="small" data-testid="vote-progress">
              {battle.progress.battles - battle.progress.left} of {battle.progress.battles} voted · {battle.progress.left} left for you
            </p>
            {Object.keys(battle.input.variables).length > 0 && (
              <div className="card pad small" data-testid="battle-input" style={{ marginBottom: 14 }}>
                {Object.entries(battle.input.variables).map(([k, v]) => (
                  <div key={k}>
                    <span className="muted">{k}:</span> {show(v)}
                  </div>
                ))}
              </div>
            )}
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "1fr 1fr",
                gap: 18,
              }}
            >
              {side("left")}
              {side("right")}
            </div>
            {battle.media_kind === "video" && !reveal && (
              <div className="row" style={{ marginTop: 10 }}>
                <Button variant="quiet" onClick={togglePlay}>
                  {playing ? "Pause both" : "Play both"} <kbd>Space</kbd>
                </Button>
                <Button variant="quiet" onClick={restart}>
                  From the start
                </Button>
              </div>
            )}
            {!reveal ? (
              <div style={{ marginTop: 16, display: "grid", gap: 10 }}>
                <div className="row" style={{ gap: 8 }}>
                  <Button variant="primary" busy={busy} onClick={() => void vote("left")}>
                    <kbd>1</kbd> Left
                  </Button>
                  <Button variant="primary" busy={busy} onClick={() => void vote("right")}>
                    <kbd>2</kbd> Right
                  </Button>
                  <Button variant="quiet" busy={busy} onClick={() => void vote("skip")}>
                    <kbd>S</kbd> Skip
                  </Button>
                  <Button variant="quiet" aria-expanded={bothBad} onClick={() => setBothBad(true)}>
                    <kbd>B</kbd> Both bad
                  </Button>
                </div>
                {bothBad && (
                  <div className="card pad" data-testid="both-bad">
                    <div role="radiogroup" aria-label="What is wrong with both" className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                      {BOTH_BAD_REASONS.map((r) => (
                        <Button
                          key={r.code}
                          size="small"
                          role="radio"
                          aria-checked={reason === r.code}
                          variant={reason === r.code ? "primary" : "quiet"}
                          onClick={() => setReason(r.code)}
                        >
                          {r.label}
                        </Button>
                      ))}
                    </div>
                    <label className="small">
                      Note (optional)
                      <textarea
                        rows={2}
                        value={note}
                        maxLength={2000}
                        onChange={(e) => setNote(e.target.value)}
                        style={{ width: "100%" }}
                      />
                    </label>
                    <div className="row">
                      <Button variant="primary" disabled={!reason} busy={busy} onClick={() => void vote("both_bad")}>
                        Both bad <kbd>Enter</kbd>
                      </Button>
                      <Button variant="quiet" onClick={() => setBothBad(false)}>
                        Cancel
                      </Button>
                    </div>
                  </div>
                )}
                {error && (
                  <p className="err" role="alert">
                    {error}
                  </p>
                )}
                <p className="small muted">
                  Keys: 1 left, 2 right, S skip, B both bad
                  {battle.media_kind === "video" ? ", Space plays both" : ""}.
                </p>
              </div>
            ) : (
              <div className="card pad" data-testid="reveal" style={{ marginTop: 16 }}>
                <p>
                  You chose <b>{CHOSE[reveal.my_vote.choice]}</b>. Left was <b>{reveal.left.display_name}</b>, right was{" "}
                  <b>{reveal.right.display_name}</b>.
                </p>
                <p className="small" data-testid="tally">
                  Everyone so far: {reveal.left.display_name} {reveal.tally.left} · {reveal.right.display_name} {reveal.tally.right} · both
                  bad {reveal.tally.both_bad} · skipped {reveal.tally.skip}
                  {reveal.voters && reveal.voters.length > 1 && (
                    <> · {reveal.voters.map((v) => `${v.name ?? "someone"}: ${CHOSE[v.choice]}`).join(", ")}</>
                  )}
                </p>
                {reveal.notes.length > 0 && (
                  <ul className="small" data-testid="reveal-notes">
                    {reveal.notes.map((n, i) => (
                      <li key={i}>“{n}”</li>
                    ))}
                  </ul>
                )}
                <Button variant="primary" onClick={() => void next()}>
                  Next battle <kbd>Enter</kbd>
                </Button>
              </div>
            )}
          </div>
        )}
      </div>
    </WorkspaceShell>
  );
}
