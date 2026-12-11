// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Read-aloud player: one bar for every document view (premise, script, critique).
// The server splits the document into paragraphs (POST /projects/{id}/readings), each carrying its source
// line range; document views tag their read units with data-lf / data-lt, so the highlight maps by line.
// Browser voice (speechSynthesis) by default; with a voice server the reading job emits {index, url}
// events over the job SSE stream and the bar plays them in order.

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, ApiError } from "@/lib/api/client";
import type { ReadAloudConfig, Reading, ReadingParagraph } from "@/lib/writing/api";

export const SPEEDS = [0.5, 0.75, 1, 1.15, 1.3, 1.5, 1.75, 2];

type Status = "idle" | "starting" | "reading" | "paused" | "waiting" | "done" | "error";

interface Session {
  projectId: string;
  docType: "version" | "critique";
  docId: string;
  root: HTMLElement;
  voice: "browser" | "http";
  jobId: string | null;
  paragraphs: ReadingParagraph[];
}

interface Ctx {
  /** Start reading a document; `line` picks the paragraph containing that source line. */
  listen: (o: { projectId: string; docType: "version" | "critique"; docId: string; root: HTMLElement | null; line?: number }) => void;
  stop: () => void;
  active: boolean;
  docId: string | null;
}

const ReadAloudContext = createContext<Ctx | null>(null);

export function useReadAloud(): Ctx {
  const c = useContext(ReadAloudContext);
  if (!c) throw new Error("useReadAloud outside ReadAloudProvider");
  return c;
}

function readUnits(root: HTMLElement, p: ReadingParagraph): HTMLElement[] {
  const all = Array.from(root.querySelectorAll<HTMLElement>("[data-lf]"));
  const span = (el: HTMLElement) => [Number(el.dataset.lf), Number(el.dataset.lt ?? el.dataset.lf)] as const;
  const inside = all.filter((el) => {
    const [a, b] = span(el);
    return a >= p.line_from && b <= p.line_to;
  });
  if (inside.length) return inside;
  return all.filter((el) => {
    const [a, b] = span(el);
    return a <= p.line_to && b >= p.line_from;
  });
}

export function paragraphForLine(paragraphs: ReadingParagraph[], line: number): number {
  const hit = paragraphs.findIndex((p) => p.line_from <= line && line <= p.line_to);
  if (hit >= 0) return hit;
  const after = paragraphs.findIndex((p) => p.line_from >= line);
  return after >= 0 ? after : 0;
}

export function ReadAloudProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [i, setI] = useState(0);
  const [status, setStatus] = useState<Status>("idle");
  const [error, setError] = useState<string | null>(null);
  const [rate, setRate] = useState(1);
  const [urls, setUrls] = useState<Record<number, string>>({});
  const [kick, setKick] = useState(0); // bump to re-speak the current paragraph (e.g. new speed)
  const audio = useRef<HTMLAudioElement | null>(null);
  const token = useRef(0); // bumps on every stop/jump so stale utterance callbacks are ignored
  const sessionRef = useRef<Session | null>(null);
  sessionRef.current = session;
  const rateRef = useRef(rate);
  rateRef.current = rate;

  // The remembered speed lives on the account (PATCH /me/settings), so it follows the person across devices.
  const configReady = useRef<Promise<void> | null>(null);
  useEffect(() => {
    configReady.current = api
      .get<ReadAloudConfig>("/readaloud/config")
      .then((c) => {
        const r = Number(c.read_speed) || 1;
        rateRef.current = r;
        setRate(r);
      })
      .catch(() => {});
  }, []);

  const clearMarks = useCallback((root: HTMLElement | undefined) => {
    root?.querySelectorAll(".reading").forEach((el) => el.classList.remove("reading"));
    root?.classList.remove("listening");
  }, []);

  const halt = useCallback(() => {
    token.current++;
    if (typeof window !== "undefined" && "speechSynthesis" in window) window.speechSynthesis.cancel();
    audio.current?.pause();
  }, []);

  const stop = useCallback(() => {
    halt();
    clearMarks(sessionRef.current?.root);
    setSession(null);
    setStatus("idle");
    setError(null);
    setUrls({});
  }, [halt, clearMarks]);

  const listen: Ctx["listen"] = useCallback(
    async ({ projectId, docType, docId, root, line }) => {
      if (!root) return;
      halt();
      clearMarks(sessionRef.current?.root);
      setStatus("starting");
      setError(null);
      setUrls({});
      await configReady.current;
      try {
        const body: Record<string, unknown> = { doc_type: docType, doc_id: docId, start: 0 };
        if (line) body.start_line = line;
        const r = await api.post<Reading>(`/projects/${encodeURIComponent(projectId)}/readings`, body);
        if (!r.paragraphs.length) {
          setStatus("error");
          setError("Nothing to read on this page.");
          return;
        }
        const start = line && r.start === 0 ? paragraphForLine(r.paragraphs, line) : r.start;
        root.classList.add("listening");
        setSession({ projectId, docType, docId, root, voice: r.voice, jobId: r.job_id, paragraphs: r.paragraphs });
        setI(Math.min(Math.max(start, 0), r.paragraphs.length - 1));
        setStatus("reading");
      } catch (e) {
        setSession(null);
        setStatus("error");
        setError(e instanceof ApiError && e.status === 404 ? "This document is not available to you." : e instanceof Error ? e.message : "Could not start reading.");
      }
    },
    [halt, clearMarks],
  );

  // Highlight and follow the current paragraph.
  useEffect(() => {
    if (!session) return;
    const p = session.paragraphs[i];
    session.root.querySelectorAll(".reading").forEach((el) => el.classList.remove("reading"));
    if (!p) return;
    const els = readUnits(session.root, p);
    els.forEach((el) => el.classList.add("reading"));
    const el = els[0];
    if (el) {
      const box = el.getBoundingClientRect();
      if (box.top < 90 || box.bottom > window.innerHeight - 90) el.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }, [session, i]);

  // Server voice: collect {index, url} events from the reading job.
  useEffect(() => {
    if (!session?.jobId) return;
    const es = new EventSource(`/api/jobs/${encodeURIComponent(session.jobId)}/events`);
    const onEvent = (ev: MessageEvent) => {
      let d: Record<string, unknown> = {};
      try {
        d = JSON.parse(ev.data);
      } catch {
        return;
      }
      const payload = (d.payload && typeof d.payload === "object" ? d.payload : d) as Record<string, unknown>;
      if (typeof payload.index === "number" && typeof payload.url === "string") {
        const idx = payload.index;
        const url = payload.url;
        setUrls((u) => ({ ...u, [idx]: url }));
      }
      const state = payload.state ?? d.state;
      if (state === "failed") {
        setStatus("error");
        setError("The voice server is not answering.");
        es.close();
      }
    };
    for (const k of ["message", "progress", "voiced", "state", "text"]) es.addEventListener(k, onEvent as EventListener);
    return () => es.close();
  }, [session?.jobId]);

  const advance = useCallback(() => {
    const s = sessionRef.current;
    if (!s) return;
    setI((cur) => {
      if (cur + 1 < s.paragraphs.length) return cur + 1;
      setStatus("done");
      return cur;
    });
  }, []);

  // Speak or play the current paragraph whenever reading.
  useEffect(() => {
    if (!session || status !== "reading" && status !== "waiting") return;
    const p = session.paragraphs[i];
    if (!p) return;
    const my = ++token.current;
    if (session.voice === "browser") {
      if (!("speechSynthesis" in window)) {
        setStatus("error");
        setError("This browser cannot read aloud.");
        return;
      }
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(p.text);
      u.rate = rateRef.current;
      u.onend = () => {
        if (token.current === my) advance();
      };
      u.onerror = () => {
        if (token.current === my) advance();
      };
      window.speechSynthesis.speak(u);
      return;
    }
    const url = urls[i];
    if (!url) {
      setStatus("waiting");
      return;
    }
    setStatus("reading");
    if (!audio.current) audio.current = new Audio();
    const a = audio.current;
    a.src = url;
    a.playbackRate = rateRef.current;
    a.onended = () => {
      if (token.current === my) advance();
    };
    a.play().catch(() => {
      if (token.current === my) {
        setStatus("error");
        setError("Could not play the voiced paragraph.");
      }
    });
  }, [session, i, status === "reading" || status === "waiting", urls[i], advance, kick]); // eslint-disable-line react-hooks/exhaustive-deps

  // Clicking a paragraph while listening jumps there.
  useEffect(() => {
    if (!session) return;
    const onClick = (e: MouseEvent) => {
      const t = e.target as HTMLElement;
      if (t.closest("a, button, input, textarea, select")) return;
      const unit = t.closest<HTMLElement>("[data-lf]");
      if (!unit) return;
      halt();
      setI(paragraphForLine(session.paragraphs, Number(unit.dataset.lf)));
      setStatus("reading");
    };
    session.root.addEventListener("click", onClick);
    return () => session.root.removeEventListener("click", onClick);
  }, [session, halt]);

  const toggle = () => {
    if (status === "reading" || status === "waiting") {
      halt();
      setStatus("paused");
    } else {
      if (status === "done") setI(0);
      setStatus("reading");
    }
  };
  const jump = (k: number) => {
    if (!session) return;
    halt();
    setI(Math.max(0, Math.min(session.paragraphs.length - 1, k)));
    if (status !== "paused") setStatus("reading");
  };
  const setSpeed = (x: number) => {
    setRate(x);
    rateRef.current = x;
    if (audio.current) audio.current.playbackRate = x;
    // restart the paragraph so the browser voice picks up the new rate
    if (session?.voice === "browser" && status === "reading") {
      halt();
      setKick((k) => k + 1);
    }
    api.patch("/me/settings", { read_speed: x }).catch(() => {});
  };
  const useBrowserVoice = () => {
    if (!session) return;
    halt();
    setSession({ ...session, voice: "browser", jobId: null });
    setError(null);
    setStatus("reading");
  };

  // Space toggles play / pause while the bar is up (not while typing).
  useEffect(() => {
    if (!session) return;
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.closest?.("input, textarea, select, [contenteditable]")) return;
      if (e.code === "Space") {
        e.preventDefault();
        toggle();
      } else if (e.key === "Escape") stop();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  useEffect(() => () => halt(), [halt]);

  const ctx = useMemo<Ctx>(() => ({ listen, stop, active: !!session, docId: session?.docId ?? null }), [listen, stop, session]);
  const total = session?.paragraphs.length ?? 0;
  const pad = (n: number) => String(n).padStart(3, "0");
  const playing = status === "reading" || status === "waiting";
  const voiced = Object.keys(urls).length;

  return (
    <ReadAloudContext.Provider value={ctx}>
      {children}
      {(session || status === "starting" || status === "error") && (
        <div className="listenbar" role="region" aria-label="Listening" data-testid="listenbar" data-index={i} data-status={status}>
          <button className="lb-btn" onClick={() => jump(i - 1)} aria-label="Previous paragraph" disabled={!session || i === 0}>
            ⏮
          </button>
          <button className="lb-btn main" onClick={toggle} aria-label={playing ? "Pause" : "Play"} disabled={!session}>
            {playing ? "❚❚" : "▶"}
          </button>
          <button className="lb-btn" onClick={() => jump(i + 1)} aria-label="Next paragraph" disabled={!session || i >= total - 1}>
            ⏭
          </button>
          <span className="lb-count" aria-label="Paragraph">
            {session ? `${pad(i + 1)} / ${pad(total)}` : "··· / ···"}
          </span>
          <span className="lb-status" aria-live="polite">
            {status === "error" ? (
              <span className="lb-err">
                {error}{" "}
                {session?.voice === "http" && (
                  <button className="lb-link" onClick={useBrowserVoice}>
                    Use the browser voice
                  </button>
                )}
              </span>
            ) : status === "starting" ? (
              "Getting the page ready…"
            ) : status === "waiting" ? (
              "Voicing this paragraph…"
            ) : status === "done" ? (
              "Finished."
            ) : session?.voice === "http" ? (
              `${voiced} of ${total} voiced`
            ) : (
              "Browser voice"
            )}
          </span>
          <label className="lb-rate-wrap">
            <span className="sr-only">Speed</span>
            <select className="lb-rate" aria-label="Speed" value={rate} onChange={(e) => setSpeed(Number(e.target.value))}>
              {(SPEEDS.includes(rate) ? SPEEDS : [...SPEEDS, rate].sort((a, b) => a - b)).map((x) => (
                <option key={x} value={x}>
                  {x}×
                </option>
              ))}
            </select>
          </label>
          <button className="lb-btn" onClick={stop} aria-label="Stop listening">
            ✕
          </button>
        </div>
      )}
    </ReadAloudContext.Provider>
  );
}
