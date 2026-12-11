// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, ApiError, setCsrfToken } from "@/lib/api/client";
import type { Me, Workspace } from "@/lib/api/types";

interface Session {
  me: Me;
  reload: () => Promise<void>;
  signOut: (everywhere?: boolean) => Promise<void>;
  activateOrg: (orgId: string) => Promise<void>;
}

/** Team mode (more than one member, or a pending invitation). Solo makers never see team screens. */
export function isTeam(me: Me): boolean {
  return Boolean(workspaceOf(me)?.team);
}

/** The active workspace from /auth/me (null when the person belongs to none). */
export function workspaceOf(me: Me): Workspace | null {
  return me.workspace ?? null;
}

const SessionContext = createContext<Session | null>(null);

export async function loadMe(): Promise<Me | null> {
  try {
    const me = await api.get<Me>("/auth/me");
    setCsrfToken(me.csrf_token);
    return me;
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) return null;
    throw e;
  }
}

/** Gate for signed-in pages: loads /auth/me, sends signed-out visitors to /signin. */
export function SessionProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      const m = await loadMe();
      if (!m) {
        router.replace(`/signin?next=${encodeURIComponent(pathname || "/")}`);
        return;
      }
      setMe(m);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not reach Studio.");
    }
  }, [router, pathname]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const signOut = useCallback(
    async (everywhere = false) => {
      await api.post(everywhere ? "/auth/signout-all" : "/auth/signout");
      setCsrfToken(null);
      setMe(null);
      router.replace("/signin");
    },
    [router],
  );

  const activateOrg = useCallback(
    async (orgId: string) => {
      await api.post(`/orgs/${encodeURIComponent(orgId)}/activate`);
      await reload();
    },
    [reload],
  );

  if (error)
    return (
      <main>
        <div className="narrow blank">
          <p>Studio could not load your session: {error}</p>
        </div>
      </main>
    );
  if (!me) return <main aria-busy="true" />;
  return <SessionContext.Provider value={{ me, reload, signOut, activateOrg }}>{children}</SessionContext.Provider>;
}

export function useSession(): Session {
  const s = useContext(SessionContext);
  if (!s) throw new Error("useSession outside SessionProvider");
  return s;
}
