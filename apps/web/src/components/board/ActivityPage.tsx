// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useCallback, useEffect, useId, useState } from "react";
import { Button } from "@/components/Button";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { api, ApiError } from "@/lib/api/client";
import type { ActivityEntry, ActivityPage as Page } from "@/lib/api/board";
import type { Member } from "@/lib/api/types";
import { pid } from "@/lib/projects";
import { isTeam, useSession } from "@/lib/session/SessionProvider";
import { ActivityFeed } from "./DeskPage";
import { useProject } from "./ProjectShell";

/** Who changed what, newest first; filter by person (team mode), item and dates. */
export function ActivityPage() {
  const { project } = useProject();
  const { me } = useSession();
  const team = isTeam(me);
  const id = useId();
  const [items, setItems] = useState<ActivityEntry[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [actor, setActor] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [item, setItem] = useState<{ type: string; id: string } | null>(null);

  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    const t = q.get("item_type");
    const i = q.get("item_id");
    if (t && i) setItem({ type: t, id: i });
  }, []);

  useEffect(() => {
    if (team) api.get<Member[]>("/members").then(setMembers, () => setMembers([]));
  }, [team]);

  const query = useCallback(
    (after: string | null) => {
      const q = new URLSearchParams();
      if (actor) q.set("actor_id", actor);
      if (since) q.set("since", since);
      if (until) q.set("until", until);
      if (item) {
        q.set("item_type", item.type);
        q.set("item_id", item.id);
      }
      if (after) q.set("cursor", after);
      return `/projects/${pid(project.id)}/activity${q.size ? `?${q}` : ""}`;
    },
    [actor, since, until, item, project.id],
  );

  useEffect(() => {
    setItems(null);
    api.get<Page>(query(null)).then(
      (p) => {
        setItems(p.items);
        setCursor(p.next_cursor);
        setError(null);
      },
      (e) => {
        setItems([]);
        setError(e instanceof ApiError && e.status === 403 ? "You can't see this project's activity." : e instanceof Error ? e.message : "Could not load activity.");
      },
    );
  }, [query]);

  const more = async () => {
    if (!cursor) return;
    const p = await api.get<Page>(query(cursor));
    setItems((xs) => [...(xs ?? []), ...p.items]);
    setCursor(p.next_cursor);
  };

  return (
    <div className="wide">
      <h2 className="sec">Activity</h2>
      <p className="lede2">Every change to this project, newest first. Entries are never edited or removed.</p>
      <div className="filters">
        {team && (
          <Field label="Person" htmlFor={`${id}-who`}>
            <select id={`${id}-who`} value={actor} onChange={(e) => setActor(e.target.value)}>
              <option value="">Everyone</option>
              {members.map((m) => (
                <option key={m.user_id} value={m.user_id}>
                  {m.name}
                </option>
              ))}
            </select>
          </Field>
        )}
        <Field label="From" htmlFor={`${id}-since`}>
          <Input id={`${id}-since`} type="date" value={since} onChange={(e) => setSince(e.target.value)} />
        </Field>
        <Field label="To" htmlFor={`${id}-until`}>
          <Input id={`${id}-until`} type="date" value={until} onChange={(e) => setUntil(e.target.value)} />
        </Field>
        {item && (
          <Button variant="quiet" onClick={() => setItem(null)}>
            Showing one item · show all
          </Button>
        )}
      </div>
      {error ? (
        <p className="err" role="alert">
          {error}
        </p>
      ) : items === null ? (
        <p className="muted" aria-busy="true">
          Loading…
        </p>
      ) : (
        <>
          <ActivityFeed items={items} />
          {cursor && (
            <p>
              <Button onClick={more}>Older entries</Button>
            </p>
          )}
        </>
      )}
    </div>
  );
}
