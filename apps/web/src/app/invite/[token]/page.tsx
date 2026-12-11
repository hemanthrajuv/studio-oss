// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { use, useCallback, useEffect, useRef, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { api, ApiError, setCsrfToken } from "@/lib/api/client";
import type { InvitationAccepted, InvitationPreview, Me } from "@/lib/api/types";
import { roleLabel } from "@/lib/people";
import { loadMe } from "@/lib/session/SessionProvider";

type Ended = "expired" | "revoked" | "used_up" | "invalid";

// Set by this page, in this tab only, when the visitor clicks "Create an account" or "Sign in" here;
// read and cleared when they come back. A link alone can never make anyone join a workspace.
const INTENT = "studio.invite.accept";

function takeIntent(token: string): boolean {
  try {
    const v = sessionStorage.getItem(INTENT);
    sessionStorage.removeItem(INTENT);
    return v === token;
  } catch {
    return false;
  }
}

function setIntent(token: string) {
  try {
    sessionStorage.setItem(INTENT, token);
  } catch {
    /* storage blocked: they click Accept themselves */
  }
}

const ENDED: Record<Ended, string> = {
  expired: "This invitation has expired. Ask whoever sent it for a new one.",
  revoked: "This invitation is no longer valid. Ask whoever sent it for a new one.",
  used_up: "This invitation link is no longer valid: it has been used as many times as it allows.",
  invalid: "This invitation link is not valid. Check that you copied all of it.",
};

/** Refusals carry {detail, error}: expired | revoked | used_up (410), wrong_email (403), not_found (404). */
function errorCode(body: unknown): string | null {
  return body && typeof body === "object" && "error" in body ? String((body as { error: unknown }).error) : null;
}

function endedFrom(body: unknown): Ended | null {
  const code = errorCode(body);
  if (code === "expired" || code === "revoked" || code === "used_up") return code;
  if (code === "not_found") return "invalid";
  return null;
}

/** Accept an invitation: preview the workspace and role, then accept, or sign up / sign in and come back. */
export default function InvitePage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = use(params);
  return (
    <AppShell>
      <Invite token={token} />
    </AppShell>
  );
}

function Invite({ token }: { token: string }) {
  const router = useRouter();
  const [preview, setPreview] = useState<InvitationPreview | null>(null);
  const [ended, setEnded] = useState<Ended | null>(null);
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const auto = useRef(false);
  const t = encodeURIComponent(token);
  const here = `/invite/${t}`;

  useEffect(() => {
    (async () => {
      try {
        const p = await api.get<InvitationPreview>(`/invitations/by-token/${t}`);
        setPreview(p);
        if (!p.valid) setEnded(p.reason ?? "invalid");
      } catch (e) {
        setEnded((e instanceof ApiError && endedFrom(e.body)) || "invalid");
      }
      try {
        setMe(await loadMe());
      } catch {
        setMe(null);
      }
    })();
  }, [t]);

  const accept = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      // The server makes the inviting workspace the active one for this session.
      await api.post<InvitationAccepted>(`/invitations/by-token/${t}/accept`);
      router.replace("/");
    } catch (e) {
      const why = e instanceof ApiError ? endedFrom(e.body) : null;
      if (why) setEnded(why);
      else if (e instanceof ApiError && errorCode(e.body) === "wrong_email")
        setError(
          `This invitation was sent to ${preview?.email ?? "another email address"}. Sign in with that address to accept it.`,
        );
      else setError(e instanceof Error ? e.message : "Could not accept the invitation.");
      setBusy(false);
    }
  }, [t, router, preview?.email]);

  // Coming back from sign-up or sign-in that this page started: the visitor already chose to join.
  useEffect(() => {
    if (auto.current || !me || !preview?.valid || ended) return;
    auto.current = true;
    if (takeIntent(token)) void accept();
  }, [me, preview, ended, accept, token]);

  const signOut = async () => {
    await api.post("/auth/signout");
    setCsrfToken(null);
    setMe(null);
  };

  if (ended)
    return (
      <div className="narrow blank" data-testid="invite-ended" data-reason={ended}>
        <p role="alert">{ENDED[ended]}</p>
        <Link className="btn" href="/">
          Go to the desk
        </Link>
      </div>
    );

  if (!preview || me === undefined) return <div className="narrow" aria-busy="true" />;

  const back = encodeURIComponent(here);

  return (
    <div className="narrow">
      <h1 className="big">Join {preview.workspace_name}</h1>
      <p className="lede2">
        You are invited as <b>{roleLabel(preview.role).toLowerCase()}</b>
        {preview.project_title ? (
          <>
            {" "}
            on <b>{preview.project_title}</b>
          </>
        ) : null}
        . Joining never takes you out of any other workspace.
      </p>
      <Card>
        {me ? (
          <>
            <p style={{ marginTop: 0 }}>
              Signed in as <b>{me.user.email}</b>.
            </p>
            {error && (
              <p className="err" role="alert">
                {error}
              </p>
            )}
            <div className="row" style={{ justifyContent: "space-between", marginTop: 18 }}>
              <Button variant="primary" busy={busy} onClick={accept}>
                Accept invitation
              </Button>
              <Button variant="quiet" size="small" onClick={signOut}>
                Not you? Sign out
              </Button>
            </div>
          </>
        ) : (
          <>
            <p style={{ marginTop: 0 }}>Create an account to join, or sign in if you already have one.</p>
            <div className="row" style={{ marginTop: 18 }}>
              <Link className="btn primary" href={`/signup?next=${back}`} onClick={() => setIntent(token)}>
                Create an account
              </Link>
              <Link className="btn" href={`/signin?next=${back}`} onClick={() => setIntent(token)}>
                Sign in
              </Link>
            </div>
          </>
        )}
      </Card>
    </div>
  );
}
