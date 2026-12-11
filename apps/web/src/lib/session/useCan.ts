// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import type { MyPermissions } from "@/lib/api/types";
import { useSession } from "@/lib/session/SessionProvider";

// One request per (session, workspace, project) answer, shared by every component that asks.
// The key carries the active org and a session epoch so a switch or a reload asks again.
const cache = new Map<string, Promise<Set<string>>>();
let epoch = 0;

/** Forget every cached answer, e.g. after a role change that may affect the signed-in person. */
export function forgetPermissions() {
  epoch += 1;
  cache.clear();
}

function load(key: string, projectId?: string): Promise<Set<string>> {
  let p = cache.get(key);
  if (!p) {
    const q = projectId ? `?project_id=${encodeURIComponent(projectId)}` : "";
    p = api
      .get<MyPermissions>(`/me/permissions${q}`)
      .then((r) => new Set(r.permissions))
      .catch((e) => {
        cache.delete(key);
        throw e;
      });
    cache.set(key, p);
  }
  return p;
}

/**
 * The permissions the signed-in person holds in the active workspace, or in one project when
 * projectId is given. null while loading (and on error): callers hide the action until it is known.
 */
export function usePermissions(projectId?: string): Set<string> | null {
  const { me } = useSession();
  const key = `${epoch}:${me.user.id}:${me.active_org_id ?? ""}:${projectId ?? ""}`;
  const [state, setState] = useState<{ key: string; perms: Set<string> } | null>(null);

  useEffect(() => {
    let live = true;
    load(key, projectId).then(
      (perms) => live && setState({ key, perms }),
      () => live && setState({ key, perms: new Set() }),
    );
    return () => {
      live = false;
    };
  }, [key, projectId]);

  return state && state.key === key ? state.perms : null;
}

/** True only once the server has said the person holds `permission` (here, or on projectId). */
export function useCan(permission: string, projectId?: string): boolean {
  const perms = usePermissions(projectId);
  return perms?.has(permission) ?? false;
}
