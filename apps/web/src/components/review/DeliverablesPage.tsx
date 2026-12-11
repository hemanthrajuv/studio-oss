// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./review.css";
import "@/components/generation/generation.css";
import { useCallback, useEffect, useState } from "react";
import { useProject } from "@/components/board/ProjectShell";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { MediaImg } from "@/components/generation/MediaImg";
import { useToast } from "@/components/Toast";
import { api, ApiError } from "@/lib/api/client";
import type { Keyframe, Shot } from "@/lib/api/generation";
import { when, type Deliverable, type NewLink } from "@/lib/api/review";
import { isTeam, useSession } from "@/lib/session/SessionProvider";
import { useCan } from "@/lib/session/useCan";

interface Pickable {
  kind: string;
  id: string;
  label: string;
  media_id: string | null;
}

/** Finished keyframes of the project, shot by shot, that can go into a deliverable. */
function usePickables(projectId: string) {
  const [items, setItems] = useState<Pickable[] | null>(null);
  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const shots = await api.get<Shot[]>(`/projects/${encodeURIComponent(projectId)}/shots`);
        const per = await Promise.all(
          shots.map((s) =>
            api.get<Keyframe[]>(`/shots/${encodeURIComponent(s.id)}/keyframes`).then(
              (ks) =>
                ks
                  .filter((k) => k.state === "ready" && k.media_id)
                  .map((k) => ({ kind: "keyframe", id: k.id, label: `${s.code} ${k.tier === "final" ? "Final" : "Draft"} ${k.n}`, media_id: k.media_id ?? null })),
              () => [] as Pickable[],
            ),
          ),
        );
        if (live) setItems(per.flat());
      } catch {
        if (live) setItems([]);
      }
    })();
    return () => {
      live = false;
    };
  }, [projectId]);
  return items;
}

function Picker({ items, chosen, onChange }: { items: Pickable[] | null; chosen: string[]; onChange: (ids: string[]) => void }) {
  if (!items) return <p className="muted small">Loading outputs…</p>;
  if (!items.length) return <p className="hint small">No finished keyframes yet.</p>;
  return (
    <div className="dl-pick" role="group" aria-label="Outputs">
      {items.map((it) => (
        <label key={it.id}>
          <input
            type="checkbox"
            checked={chosen.includes(it.id)}
            onChange={(e) => onChange(e.target.checked ? [...chosen, it.id] : chosen.filter((x) => x !== it.id))}
            aria-label={it.label}
          />
          <span className="rv-thumb">{it.media_id && <MediaImg id={it.media_id} alt="" />}</span>
          <span>
            {it.label}
            {chosen.includes(it.id) && <> · #{chosen.indexOf(it.id) + 1}</>}
          </span>
        </label>
      ))}
    </div>
  );
}

/**
 * Deliverables (team mode only): group outputs, send them to a client by an expiring, revocable link,
 * see each round's decision and client comments, and send the next round.
 */
export function DeliverablesPage() {
  const { project } = useProject();
  const team = isTeam(useSession().me);
  const canManage = useCan("review.clients.manage", project.id);
  const say = useToast();
  const pid = encodeURIComponent(project.id);
  const [list, setList] = useState<Deliverable[] | null>(null);
  const [creating, setCreating] = useState(false);
  const [title, setTitle] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const items = usePickables(project.id);
  const byId = new Map((items ?? []).map((i) => [i.id, i]));

  const load = useCallback(async () => {
    try {
      setList(await api.get<Deliverable[]>(`/projects/${pid}/deliverables`));
    } catch (e) {
      if (e instanceof ApiError && (e.status === 404 || e.status === 403)) setList([]);
      else say(e instanceof Error ? e.message : "Could not load deliverables.", { bad: true });
    }
  }, [pid, say]);

  useEffect(() => {
    if (team) void load();
  }, [team, load]);

  if (!team)
    return (
      <div className="wide blank">
        <p>Client review is part of working with a team.</p>
      </div>
    );

  const create = async () => {
    setBusy(true);
    try {
      await api.post(`/projects/${pid}/deliverables`, {
        title: title.trim(),
        items: chosen.map((id) => ({ kind: byId.get(id)?.kind ?? "keyframe", id })),
      });
      setCreating(false);
      setTitle("");
      setChosen([]);
      await load();
      say("Deliverable made: round 1 is ready to send.");
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not make it.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="wide" data-testid="deliverables">
      <h2 className="sec">Deliverables</h2>
      <p className="lede2">Send outputs to a client by link. They comment and decide without an account; every send is a round.</p>
      {canManage && !creating && (
        <Button variant="primary" onClick={() => setCreating(true)}>
          New deliverable
        </Button>
      )}
      {creating && (
        <section className="ws-panel" aria-label="New deliverable">
          <h3>New deliverable</h3>
          <label className="row small" style={{ marginBottom: 10 }}>
            Title
            <input aria-label="Deliverable title" value={title} onChange={(e) => setTitle(e.target.value)} style={{ flex: 1 }} />
          </label>
          <Picker items={items} chosen={chosen} onChange={setChosen} />
          <div className="row" style={{ marginTop: 12 }}>
            <Button variant="primary" onClick={() => void create()} disabled={!title.trim() || !chosen.length} busy={busy}>
              Make deliverable
            </Button>
            <Button variant="quiet" onClick={() => setCreating(false)}>
              Cancel
            </Button>
          </div>
        </section>
      )}
      {list && list.length === 0 && !creating && <p className="hint">No deliverables yet.</p>}
      <ul className="dl-list" style={{ marginTop: 18 }}>
        {(list ?? []).map((d) => (
          <DeliverableCard key={d.id} d={d} items={items} canManage={canManage} onChanged={load} />
        ))}
      </ul>
    </div>
  );
}

function DeliverableCard({
  d,
  items,
  canManage,
  onChanged,
}: {
  d: Deliverable;
  items: Pickable[] | null;
  canManage: boolean;
  onChanged: () => Promise<void>;
}) {
  const say = useToast();
  const [fresh, setFresh] = useState<NewLink | null>(null);
  const [days, setDays] = useState(14);
  const [next, setNext] = useState<string[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const cur = d.current_round;
  const byId = new Map((items ?? []).map((i) => [i.id, i]));
  const tone = d.status.startsWith("approved") ? "stamp" : d.status.startsWith("changes") ? "flag" : "neutral";

  const run = async (what: string, fn: () => Promise<void>) => {
    setBusy(what);
    try {
      await fn();
      await onChanged();
    } catch (e) {
      say(e instanceof Error ? e.message : "That did not work.", { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const url = fresh ? `${window.location.origin}${fresh.url}` : "";

  return (
    <li className="dl-card" data-testid="deliverable" data-title={d.title}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h3 style={{ margin: 0, fontSize: 17 }}>{d.title}</h3>
        <Badge tone={tone}>{d.status}</Badge>
      </div>
      {cur && (
        <p className="small" data-testid="current-round">
          Round {cur.number}: {cur.items.map((i) => String(i.label)).join(", ")}
          {cur.decision && cur.decided_by_name && (
            <span className="muted">
              {" "}
              · {cur.decision === "approved" ? "approved" : "changes requested"} by {cur.decided_by_name} {when(cur.decided_at)}
            </span>
          )}
        </p>
      )}
      <ol className="dl-rounds" reversed aria-label="Rounds">
        {d.rounds.map((r) => (
          <li key={r.id}>
            <b>Round {r.number}</b> · sent {when(r.sent_at)}
            {r.decision ? ` · ${r.decision === "approved" ? "approved" : "changes requested"}${r.decided_by_name ? ` by ${r.decided_by_name}` : ""}` : r.closed_at ? " · closed" : " · waiting"}
            {r.client_comments ? ` · ${r.client_comments} client comment${r.client_comments === 1 ? "" : "s"}` : ""}
          </li>
        ))}
      </ol>

      <div>
        <h4 className="small muted" style={{ margin: "4px 0" }}>
          Links
        </h4>
        {d.links.length === 0 && <p className="hint small">No link yet.</p>}
        {d.links.map((l) => (
          <div key={l.id} className="dl-link" data-testid="client-link">
            <Badge tone={l.valid ? "stamp" : "bad"}>{l.revoked_at ? "revoked" : l.valid ? "valid" : "expired"}</Badge>
            <span className="muted">
              made {when(l.created_at)} · {l.revoked_at ? `revoked ${when(l.revoked_at)}` : `until ${when(l.expires_at)}`}
            </span>
            {canManage && !l.revoked_at && (
              <Button size="small" variant="quiet" busy={busy === l.id} onClick={() => void run(l.id, async () => void (await api.del(`/client-links/${l.id}`)))}>
                Revoke
              </Button>
            )}
          </div>
        ))}
        {fresh && (
          <div className="dl-link" style={{ marginTop: 6 }}>
            <input readOnly aria-label="Review link" value={url} onFocus={(e) => e.currentTarget.select()} />
            <Button size="small" onClick={() => void navigator.clipboard?.writeText(url).then(() => say("Copied."))}>
              Copy
            </Button>
            <span className="small muted">Shown once: copy it to the client now.</span>
          </div>
        )}
        {canManage && (
          <div className="row small" style={{ marginTop: 6 }}>
            <label className="row small">
              Valid for
              <input type="number" min={1} max={90} aria-label="Days valid" value={days} onChange={(e) => setDays(Number(e.target.value) || 14)} style={{ width: 60 }} />
              days
            </label>
            <Button
              size="small"
              busy={busy === "link"}
              onClick={() =>
                void run("link", async () => {
                  setFresh(await api.post<NewLink>(`/deliverables/${d.id}/links`, { expires_in_days: days }));
                })
              }
            >
              Create link
            </Button>
          </div>
        )}
      </div>

      {canManage && cur && next === null && (
        <div>
          <Button size="small" onClick={() => setNext(cur.items.map((i) => String(i.id)))}>
            Send round {cur.number + 1}
          </Button>
        </div>
      )}
      {next !== null && (
        <section aria-label={`Round ${(cur?.number ?? 0) + 1}`}>
          <p className="small muted">Pick the versions for round {(cur?.number ?? 0) + 1}. The same link opens the new round; round {cur?.number} stays readable.</p>
          <Picker items={items} chosen={next} onChange={setNext} />
          <div className="row" style={{ marginTop: 10 }}>
            <Button
              variant="primary"
              disabled={!next.length}
              busy={busy === "round"}
              onClick={() =>
                void run("round", async () => {
                  await api.post(`/deliverables/${d.id}/rounds`, { items: next.map((id) => ({ kind: byId.get(id)?.kind ?? "keyframe", id })) });
                  setNext(null);
                  say("Sent: the client now sees the new round.");
                })
              }
            >
              Send round {(cur?.number ?? 0) + 1}
            </Button>
            <Button variant="quiet" onClick={() => setNext(null)}>
              Cancel
            </Button>
          </div>
        </section>
      )}
    </li>
  );
}
