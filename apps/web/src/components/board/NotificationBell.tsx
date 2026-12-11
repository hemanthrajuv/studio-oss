// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./board.css";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/Button";
import { api } from "@/lib/api/client";
import type { Notification, NotificationList } from "@/lib/api/board";
import { when } from "@/lib/projects";

/** The bell in the top bar: unread count, the list, open marks read and follows the link. */
export function NotificationBell() {
  const router = useRouter();
  const [data, setData] = useState<NotificationList | null>(null);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    try {
      setData(await api.get<NotificationList>("/notifications"));
    } catch {
      /* the bell stays quiet if notifications are unavailable */
    }
  }, []);

  useEffect(() => {
    void load();
    const t = setInterval(load, 60_000);
    const onFocus = () => void load();
    window.addEventListener("focus", onFocus);
    return () => {
      clearInterval(t);
      window.removeEventListener("focus", onFocus);
    };
  }, [load]);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const follow = async (n: Notification) => {
    setOpen(false);
    if (!n.read_at) {
      setData((d) => d && { unread: Math.max(0, d.unread - 1), items: d.items.map((x) => (x.id === n.id ? { ...x, read_at: new Date().toISOString() } : x)) });
      api.post(`/notifications/${encodeURIComponent(n.id)}/read`).catch(() => void load());
    }
    if (n.link) router.push(n.link);
  };

  const readAll = async () => {
    await api.post("/notifications/read-all").catch(() => undefined);
    await load();
  };

  const unread = data?.unread ?? 0;
  return (
    <div className="bell" ref={ref}>
      <Button
        size="small"
        variant="quiet"
        aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}
        aria-expanded={open}
        onClick={() => {
          setOpen((o) => !o);
          if (!open) void load();
        }}
        data-testid="bell"
      >
        <svg viewBox="0 0 20 20" width="17" height="17" aria-hidden="true">
          <path d="M10 3a4.5 4.5 0 0 0-4.5 4.5V11L4 14h12l-1.5-3V7.5A4.5 4.5 0 0 0 10 3Z M8 16a2 2 0 0 0 4 0" fill="none" stroke="currentColor" strokeWidth="1.5" />
        </svg>
        {unread > 0 && (
          <span className="count" data-testid="bell-count">
            {unread}
          </span>
        )}
      </Button>
      {open && (
        <div className="panel" role="dialog" aria-label="Notifications">
          <header>
            <span>Notifications</span>
            {unread > 0 && (
              <Button size="small" variant="quiet" onClick={readAll}>
                Mark all read
              </Button>
            )}
          </header>
          {!data || data.items.length === 0 ? (
            <p className="none">Nothing new.</p>
          ) : (
            <ul>
              {data.items.map((n) => (
                <li key={n.id} className={n.read_at ? undefined : "unread"}>
                  <button type="button" onClick={() => follow(n)}>
                    {n.text}
                    <small>{when(n.created_at)}</small>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
