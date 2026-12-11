// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// copilot-and-mcp 5.1-5.2: the copilot drawer (studio-design screen 16). API by cm1: a thread per project
// (POST /copilot/threads), a question queues a `copilot.reply` job whose text streams over the job's SSE,
// then the thread (GET /copilot/threads/{id}) holds the answer, its citations and its action cards. The copilot
// only proposes; a card runs only on Confirm (POST /copilot/actions/{id}/confirm), as the signed-in person.

import "./copilot.css";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Badge, type BadgeTone } from "@/components/Badge";
import { Button } from "@/components/Button";
import { useJob } from "@/components/JobProgress";
import { api } from "@/lib/api/client";
import { gpuTime, money } from "@/lib/api/generation";
import type { components } from "@/lib/api/schema";

type Thread = components["schemas"]["CopilotThreadOut"];
type Message = components["schemas"]["CopilotMessageOut"];
type Action = components["schemas"]["CopilotActionOut"];
type Asked = components["schemas"]["CopilotAsked"];

const GREETING = "I can see the page you're on. Ask me to explain, draft or change something. I'll show what I'd do, and nothing changes until you confirm.";

/** Suggestion chips per page (design: "What's next?", "Why was this rejected?", "Which model for a close-up?"). */
const SUGGEST: Record<string, string[]> = {
  desk: ["What's next?", "How much have we spent?"],
  board: ["What's next?"],
  project: ["What's next?"],
  shots: ["Which model for a close-up?"],
  shot: ["Why was this rejected?", "Which model for a close-up?"],
  take: ["Why was this rejected?"],
  keyframe: ["Why was this rejected?"],
  review: ["What's next?"],
  script: ["What's weak in this draft?"],
  edit: ["What's next?"],
  trace: ["Why was this slow?"],
};

const SUBJECTS: Record<string, string> = { shots: "shot_id", takes: "take_id", keyframes: "keyframe_id", traces: "trace_id", reviews: "review_id" };
const UUIDISH = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The page as the copilot sees it: route with ids as placeholders, the project, and the ids on the page. */
export function pageOf(pathname: string) {
  const parts = pathname.split("/").filter(Boolean);
  let projectId: string | null = null;
  const refs: Record<string, string> = {};
  const route = parts.map((p, i) => {
    const prev = parts[i - 1];
    if (prev === "p" && i === 1) {
      projectId = p;
      return "[project]";
    }
    if (UUIDISH.test(p)) {
      if (prev && SUBJECTS[prev]) refs[SUBJECTS[prev]] = p;
      return "[id]";
    }
    return p;
  });
  const words = route.filter((p) => !p.startsWith("[") && p !== "p");
  const last = words.at(-1) ?? (projectId ? "project" : "desk");
  // /p/x/shots/<id> is one shot, /p/x/shots the list
  const key = UUIDISH.test(parts.at(-1) ?? "") && last.endsWith("s") ? last.slice(0, -1) : last;
  return { route: "/" + route.join("/"), projectId: projectId as string | null, refs, key };
}

const storeKey = (projectId: string | null) => `studio.copilot.${projectId ?? "workspace"}`;

/** The top-bar button and the drawer. Rendered only for people with `copilot.use` (never clients). */
export function CopilotButton() {
  // mounted only once permissions are known (client side), so sessionStorage can be read on first render
  const [open, setOpenState] = useState(() => typeof window !== "undefined" && sessionStorage.getItem("studio.copilot.open") === "1");
  const setOpen = (o: boolean) => {
    sessionStorage.setItem("studio.copilot.open", o ? "1" : "0");
    setOpenState(o);
  };
  useEffect(() => {
    document.body.classList.toggle("with-copilot", open);
    return () => document.body.classList.remove("with-copilot");
  }, [open]);
  return (
    <>
      <Button size="small" className="copilot-btn" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="spark" aria-hidden="true" />
        Copilot
      </Button>
      {open && <CopilotDrawer onClose={() => setOpen(false)} />}
    </>
  );
}

function CopilotDrawer({ onClose }: { onClose: () => void }) {
  const pathname = usePathname();
  const page = useMemo(() => pageOf(pathname), [pathname]);
  const [thread, setThread] = useState<Thread | null>(null);
  const [pending, setPending] = useState<{ text: string; job: string } | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);

  const load = useCallback(async (id: string) => setThread(await api.get<Thread>(`/copilot/threads/${id}`)), []);

  // one conversation per project, kept for the browser tab
  useEffect(() => {
    let gone = false;
    (async () => {
      setThread(null);
      const saved = sessionStorage.getItem(storeKey(page.projectId));
      try {
        if (saved) return void (await load(saved));
      } catch {
        sessionStorage.removeItem(storeKey(page.projectId));
      }
      try {
        const t = await api.post<Thread>("/copilot/threads", { project_id: page.projectId });
        if (gone) return;
        sessionStorage.setItem(storeKey(page.projectId), t.id);
        setThread(t);
      } catch (e) {
        if (!gone) setError(e instanceof Error ? e.message : "The copilot is not available.");
      }
    })();
    return () => {
      gone = true;
    };
  }, [page.projectId, load]);

  const reply = useJob(pending?.job ?? null, undefined, () => {
    if (thread) void load(thread.id).finally(() => setPending(null));
  });

  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [thread, pending, reply.text]);

  const send = async (t: string) => {
    if (!t.trim() || !thread || pending) return;
    setText("");
    setError(null);
    try {
      const r = await api.post<Asked>(`/copilot/threads/${thread.id}/messages`, {
        text: t.trim(),
        page: { route: page.route, project_id: page.projectId, subject_refs: page.refs },
      });
      setThread((th) => (th ? { ...th, messages: [...th.messages, r.message] } : th));
      setPending({ text: t, job: r.job_id });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not ask.");
    }
  };

  const onAction = (a: Action) => {
    setThread((th) => (th ? { ...th, actions: th.actions.map((x) => (x.id === a.id ? a : x)) } : th));
    // pages that reload on focus (the board, the desk) pick up the change at once
    if (a.status === "done") window.dispatchEvent(new Event("focus"));
  };

  const where = [page.route.replace(/^\//, "") || "desk", thread ? `model: ${thread.model}` : null].filter(Boolean).join(" · ");
  const actionsOf = (m: Message) => (thread?.actions ?? []).filter((a) => a.message_id === m.id);

  return (
    <aside className="copilot" aria-label="Copilot" data-testid="copilot">
      <header>
        <b>Copilot</b>
        <Button size="small" variant="quiet" onClick={onClose} aria-label="Close copilot">
          ✕
        </Button>
      </header>
      <div className="ctx" data-testid="copilot-context">
        Looking at: {where}
      </div>
      <div className="log" data-testid="copilot-log" aria-live="polite">
        <div className="msg ai">{GREETING}</div>
        {thread?.messages.map((m) => (
          <Fragment key={m.id}>
            {m.role === "user" ? (
              <div className="msg you">{m.text}</div>
            ) : (
              <div className="msg ai" data-testid="copilot-answer">
                <Linked text={m.text || "I have nothing to add."} />
                {m.citations.length > 0 && (
                  <div className="acts" data-testid="copilot-citations">
                    Sources:{" "}
                    {(m.citations as { href: string; title: string; pack: string; entry_id: string }[]).map((c) => (
                      <Link key={`${c.pack}/${c.entry_id}`} href={c.href} className="btn small">
                        {c.title || c.entry_id}
                      </Link>
                    ))}
                  </div>
                )}
              </div>
            )}
            {actionsOf(m).map((a) => (
              <ActionCard key={a.id} action={a} onChange={onAction} />
            ))}
          </Fragment>
        ))}
        {pending && (
          <div className="msg ai pending" data-testid="copilot-streaming">
            {reply.text ? <Linked text={reply.text} /> : "Reading the page…"}
          </div>
        )}
        {error && (
          <p className="err" role="alert">
            {error}
          </p>
        )}
        <div ref={end} />
      </div>
      <div className="sugg" aria-label="Suggestions">
        {(SUGGEST[page.key] ?? SUGGEST.desk).map((s) => (
          <button key={s} type="button" disabled={!thread || !!pending} onClick={() => void send(s)}>
            {s}
          </button>
        ))}
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void send(text);
        }}
      >
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Ask, or tell it what to change" aria-label="Message the copilot" disabled={!thread} />
        <Button type="submit" variant="primary" disabled={!thread || !!pending || !text.trim()}>
          Send
        </Button>
      </form>
    </aside>
  );
}

/**
 * An answer's link target as an in-app path, or null. The text is model output and may carry injected
 * instructions, so only same-origin paths survive: the href is parsed against this origin (which also
 * normalises `/\\evil.com` and other parser tricks), and anything with control characters or backslashes
 * is refused outright.
 */
export function appPath(href: string): string | null {
  if (!href.startsWith("/") || /[\\\u0000-\u001f\u007f]/.test(href)) return null;
  try {
    const u = new URL(href, window.location.origin);
    return u.origin === window.location.origin ? u.pathname + u.search + u.hash : null;
  } catch {
    return null;
  }
}

/** Text with markdown links: same-origin app paths become links; any other target keeps only its label. */
function Linked({ text }: { text: string }) {
  const out: ReactNode[] = [];
  const re = /\[([^\]]+)\]\(([^)\s]+)\)/g;
  let last = 0;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    out.push(text.slice(last, m.index));
    const [, label, href] = m;
    const to = appPath(href);
    out.push(
      to ? (
        <Link key={m.index} href={to}>
          {label}
        </Link>
      ) : (
        label
      ),
    );
    last = m.index + m[0].length;
  }
  out.push(text.slice(last));
  return <>{out}</>;
}

const STATUS_TONE: Record<string, BadgeTone> = { proposed: "flag", needs_reconfirm: "flag", done: "stamp", refused: "bad", expired: "neutral", dismissed: "neutral" };
const STATUS_LABEL: Record<string, string> = { proposed: "waiting for you", needs_reconfirm: "price changed", done: "done", refused: "refused", expired: "expired", dismissed: "dismissed" };

interface QuoteSnap {
  total_usd?: string | number;
  gpu_seconds?: number;
  items?: { model_id?: string; operation?: string; count?: number }[];
  expires_at?: string;
}

/** What went wrong, from the API error body the action stored. */
function reason(a: Action): string {
  const r = a.result as { message?: string; detail?: unknown; error?: string } | null;
  const msg = r?.message ?? (typeof r?.detail === "string" ? r.detail : null) ?? r?.error ?? "The app refused it.";
  return a.result_status ? `${msg} (${a.result_status})` : msg;
}

function ActionCard({ action: a, onChange }: { action: Action; onChange: (a: Action) => void }) {
  const [busy, setBusy] = useState<"confirm" | "dismiss" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const q = a.quote as QuoteSnap | null;
  const open = a.status === "proposed" || a.status === "needs_reconfirm";
  const inputs = Object.entries(a.args ?? {});

  const act = async (what: "confirm" | "dismiss") => {
    setBusy(what);
    setError(null);
    try {
      onChange(await api.post<Action>(`/copilot/actions/${a.id}/${what}`, {}));
    } catch (e) {
      setError(e instanceof Error ? e.message : "That did not work.");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="action" data-testid="copilot-action" data-status={a.status} data-tool={a.tool}>
      <div className="head">
        <b>{a.summary}</b>
        <Badge tone={STATUS_TONE[a.status] ?? "neutral"}>{STATUS_LABEL[a.status] ?? a.status}</Badge>
      </div>
      {inputs.length > 0 && (
        <dl>
          {inputs.map(([k, v]) => (
            <Fragment key={k}>
              <dt>{k.replace(/_/g, " ")}</dt>
              <dd className="mono">{typeof v === "string" ? v : JSON.stringify(v)}</dd>
            </Fragment>
          ))}
        </dl>
      )}
      {q && (
        <div className="quote" data-testid="copilot-quote">
          {(q.items ?? []).map((it, i) => (
            <div key={i}>
              {it.count ?? 1} × {String(it.operation ?? "").replace(".", " ")} · <span className="mono">{it.model_id}</span>
            </div>
          ))}
          <div>
            <b data-testid="copilot-price">{money(q.total_usd)}</b> · GPU time {gpuTime(q.gpu_seconds)}
            {q.expires_at && <> · valid until {new Date(q.expires_at).toLocaleTimeString()}</>}
          </div>
          {a.status === "needs_reconfirm" && <div className="err">The quote changed. Confirm the new price, or dismiss.</div>}
          {open && <div className="muted">Nothing runs until you confirm.</div>}
        </div>
      )}
      {a.status === "done" && <div className="small" data-testid="copilot-result">Done.</div>}
      {a.status === "refused" && (
        <div className="err small" data-testid="copilot-refusal">
          {reason(a)}
        </div>
      )}
      {error && (
        <div className="err small" role="alert">
          {error}
        </div>
      )}
      {open && (
        <div className="row">
          <Button size="small" variant="primary" busy={busy === "confirm"} disabled={!!busy} onClick={() => void act("confirm")}>
            {q && Number(q.total_usd) > 0 ? `Confirm, ${money(q.total_usd)}` : "Confirm"}
          </Button>
          <Button size="small" variant="quiet" busy={busy === "dismiss"} disabled={!!busy} onClick={() => void act("dismiss")}>
            Dismiss
          </Button>
        </div>
      )}
    </div>
  );
}
