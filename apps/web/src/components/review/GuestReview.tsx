// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./review.css";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Button } from "@/components/Button";
import { errorMessage } from "@/lib/api/client";
import { when, type GuestComment, type GuestView } from "@/lib/api/review";
import { CommentLayer, type CommentSource, type Thread } from "./CommentLayer";

// The link session cookie (`studio_review`, HttpOnly, set by the API only) rides along on /api/review-link/*.
// Which link this browser last opened is remembered so a returning client skips the name prompt; the
// cookie itself is never read or written here.
const MARK = "studio-review-link";

class LinkError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function call<T>(method: string, path: string, body?: unknown, csrf?: string | null): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (csrf) headers["X-CSRF-Token"] = csrf;
  const res = await fetch(`/api${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), credentials: "same-origin" });
  const text = await res.text();
  let data: unknown;
  try {
    data = text ? JSON.parse(text) : undefined;
  } catch {
    data = text;
  }
  if (!res.ok) throw new LinkError(res.status, errorMessage(data, `HTTP ${res.status}`));
  return data as T;
}

function thread(c: GuestComment): Thread {
  return {
    id: c.id,
    frame: c.frame,
    x: c.x,
    y: c.y,
    body: c.body,
    drawing: c.drawing as Record<string, unknown>[] | null,
    parent_id: c.parent_id,
    author: c.author_name,
    created_at: c.created_at,
    replies: (c.replies ?? []).map(thread),
  };
}

type State = { kind: "loading" } | { kind: "name"; error?: string } | { kind: "invalid" } | { kind: "open"; view: GuestView };

/**
 * The client's review page for one link: a name, then the current round's items with a player, frame
 * comments and one decision per round. No account, no app chrome, nothing outside the round.
 */
export function GuestReview({ token }: { token: string }) {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [at, setAt] = useState(0);
  const [notice, alertInline] = useState<string | null>(null);

  const fail = (e: unknown) => {
    if (e instanceof LinkError && (e.status === 410 || e.status === 404)) {
      try {
        localStorage.removeItem(MARK);
      } catch {
        /* private mode */
      }
      setState({ kind: "invalid" });
      return true;
    }
    return false;
  };

  const refresh = useCallback(async () => {
    try {
      const view = await call<GuestView>("GET", "/review-link/round");
      setState({ kind: "open", view });
    } catch (e) {
      if (!fail(e)) setState({ kind: "name" });
    }
  }, []);

  useEffect(() => {
    let mine = false;
    try {
      mine = localStorage.getItem(MARK) === token;
    } catch {
      /* private mode */
    }
    if (mine) void refresh();
    else setState({ kind: "name" });
  }, [token, refresh]);

  const start = async () => {
    setBusy(true);
    try {
      await call("POST", `/review-links/${encodeURIComponent(token)}/session`, { name: name.trim() });
      try {
        localStorage.setItem(MARK, token);
      } catch {
        /* private mode */
      }
      await refresh();
    } catch (e) {
      if (!fail(e)) setState({ kind: "name", error: e instanceof Error ? e.message : "Could not open the link." });
    } finally {
      setBusy(false);
    }
  };

  const view = state.kind === "open" ? state.view : null;
  const csrf = view?.csrf_token ?? null;
  const items = useMemo(() => view?.items ?? [], [view]);
  const item = items[Math.min(at, Math.max(0, items.length - 1))];

  const source = useMemo<CommentSource | null>(() => {
    if (!item) return null;
    return {
      key: `${view?.round.number}:${at}:${item.comments.length}`,
      canComment: !view?.round.decision,
      load: async () => ({ open: item.comments.map(thread), resolved: [] }),
      create: async (c) => {
        try {
          await call("POST", "/review-link/comments", { kind: item.kind, id: item.id, ...c }, csrf);
        } catch (e) {
          if (fail(e)) return;
          throw e;
        }
        await refresh();
      },
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [item, at, csrf, refresh, view?.round.number, view?.round.decision]);

  const decide = async (decision: "approved" | "changes") => {
    setBusy(true);
    try {
      const v = await call<GuestView>("POST", "/review-link/decision", { decision }, csrf);
      setState({ kind: "open", view: v });
    } catch (e) {
      if (!fail(e)) alertInline(e instanceof Error ? e.message : "Could not record the decision.");
    } finally {
      setBusy(false);
    }
  };
  if (state.kind === "loading") return <main className="guest" aria-busy="true" />;
  if (state.kind === "invalid")
    return (
      <main className="guest">
        <div className="guest-card" data-testid="link-invalid">
          <h1>This review link is no longer valid.</h1>
          <p className="muted">It has expired or was revoked. Ask the person who sent it for a new link.</p>
        </div>
      </main>
    );
  if (state.kind === "name")
    return (
      <main className="guest">
        <form
          className="guest-card"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim()) void start();
          }}
        >
          <h1>You have been sent something to review.</h1>
          <p className="muted">Your name goes with your comments and decision. No account needed.</p>
          <label className="row">
            Your name
            <input aria-label="Your name" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} autoFocus style={{ flex: 1 }} />
          </label>
          {state.error && <p className="err">{state.error}</p>}
          <div>
            <Button type="submit" variant="primary" disabled={!name.trim()} busy={busy}>
              Open
            </Button>
          </div>
        </form>
      </main>
    );

  const v = state.view;
  const r = v.round;
  return (
    <main className="guest" data-testid="guest-review">
      <header className="guest-head">
        <h1>{v.title}</h1>
        <span className="small muted" data-testid="guest-round">
          Round {r.number} · {v.items.length} item{v.items.length === 1 ? "" : "s"} · reviewing as {v.you}
        </span>
      </header>
      <div className="guest-body">
        {item && source && (
          <CommentLayer
            key={`${r.number}:${at}`}
            source={source}
            src={item.media?.url}
            isVideo={item.is_video}
            fps={item.fps}
            alt={item.label}
            caption={item.label.toUpperCase()}
          />
        )}
        {items.length > 1 && (
          <div className="guest-strip" role="list" aria-label="Items">
            {items.map((it, i) => (
              <button key={i} role="listitem" type="button" aria-current={i === at ? "true" : undefined} onClick={() => setAt(i)}>
                <span className="rv-thumb">
                  {it.media?.url &&
                    (it.is_video ? (
                      <video src={it.media.url} muted preload="metadata" />
                    ) : (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={it.media.url} alt="" />
                    ))}
                </span>
                {it.label}
                {it.comments.length ? ` · ${it.comments.length}` : ""}
              </button>
            ))}
          </div>
        )}
        <section className="ws-panel" aria-label="Decision">
          <h3>Your decision on round {r.number}</h3>
          {r.decision ? (
            <p data-testid="guest-decision">
              {r.decision === "approved" ? "Approved" : "Changes requested"}
              {r.decided_by_name ? ` by ${r.decided_by_name}` : ""} {when(r.decided_at)}. Thank you: the team has it.
            </p>
          ) : (
            <div className="guest-decide">
              <Button variant="stamp" busy={busy} onClick={() => void decide("approved")}>
                Approve round {r.number}
              </Button>
              <Button busy={busy} onClick={() => void decide("changes")}>
                Request changes
              </Button>
              <span className="small muted">One decision per round. Leave comments first if you want changes.</span>
            </div>
          )}
          {notice && <p className="err">{notice}</p>}
        </section>
      </div>
    </main>
  );
}
