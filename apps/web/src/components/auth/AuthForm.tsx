// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useId, useState, type FormEvent } from "react";
import { api, ApiError, setCsrfToken } from "@/lib/api/client";
import type { Me } from "@/lib/api/types";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";

const MIN_PASSWORD = 10;

/** Only follow same-site relative paths after sign-in (no open redirect). */
function safeNext(next: string | null): string {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
}

export function AuthForm({ mode }: { mode: "signin" | "signup" }) {
  const router = useRouter();
  const params = useSearchParams();
  const id = useId();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pwError, setPwError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const signup = mode === "signup";
  // Keep where the visitor was going (e.g. an invitation) when they switch between the two forms.
  const nextParam = params.get("next");
  const carry = nextParam ? `?next=${encodeURIComponent(safeNext(nextParam))}` : "";

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setPwError(null);
    if (signup && password.length < MIN_PASSWORD) {
      setPwError(`Use at least ${MIN_PASSWORD} characters.`);
      return;
    }
    setBusy(true);
    try {
      const me = signup
        ? await api.post<Me>("/auth/signup", { name: name.trim(), email: email.trim(), password })
        : await api.post<Me>("/auth/signin", { email: email.trim(), password });
      setCsrfToken(me.csrf_token);
      router.replace(safeNext(params.get("next")));
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) setError("Too many attempts. Wait a few minutes and try again.");
      else setError(err instanceof Error ? err.message : "Something went wrong.");
      setBusy(false);
    }
  };

  return (
    <div className="narrow">
      <h1 className="big">{signup ? "Start a studio" : "Sign in"}</h1>
      <p className="lede2">
        {signup
          ? "One account, a workspace of your own. You can bring a team in later."
          : "Welcome back to the desk."}
      </p>
      <Card>
        <form onSubmit={submit} noValidate aria-label={signup ? "Sign up" : "Sign in"}>
          {signup && (
            <Field label="Your name" htmlFor={`${id}-name`}>
              <Input id={`${id}-name`} name="name" autoComplete="name" required value={name} onChange={(e) => setName(e.target.value)} />
            </Field>
          )}
          <Field label="Email" htmlFor={`${id}-email`}>
            <Input
              id={`${id}-email`}
              name="email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </Field>
          <Field
            label="Password"
            htmlFor={`${id}-pw`}
            hint={signup ? `At least ${MIN_PASSWORD} characters.` : undefined}
            error={pwError}
          >
            <Input
              id={`${id}-pw`}
              name="password"
              type="password"
              autoComplete={signup ? "new-password" : "current-password"}
              required
              aria-invalid={pwError ? "true" : undefined}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </Field>
          {error && (
            <p className="err" role="alert">
              {error}
            </p>
          )}
          <div className="row" style={{ justifyContent: "space-between", marginTop: 18 }}>
            <Button type="submit" variant="primary" busy={busy}>
              {signup ? "Create account" : "Sign in"}
            </Button>
            {signup ? (
              <Link href={`/signin${carry}`} className="small muted">
                Have an account? Sign in
              </Link>
            ) : (
              <Link href={`/signup${carry}`} className="small muted">
                New here? Create an account
              </Link>
            )}
          </div>
        </form>
      </Card>
    </div>
  );
}
