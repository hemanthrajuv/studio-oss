// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./generation.css";
import Link from "next/link";
import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import { refusal, type ComfyWorkflow, type Provider, type ProviderTest } from "@/lib/api/generation";
import { usePermissions } from "@/lib/session/useCan";

/** Non-secret settings a provider asks for, by provider id. Everything else needs only a key. */
const CONFIG_FIELDS: Record<string, { key: string; label: string; hint: string; placeholder: string }[]> = {
  comfyui: [
    {
      key: "base_url",
      label: "ComfyUI address",
      hint: "Where your ComfyUI server answers, e.g. https://comfy.example.com. Private addresses need the operator's allowlist.",
      placeholder: "https://",
    },
  ],
};

/**
 * Settings → Providers: each installed provider with its load state, its models and this workspace's
 * account. A saved key never comes back; only its last four characters are shown.
 */
export function ProvidersPage() {
  const say = useToast();
  const perms = usePermissions();
  const [providers, setProviders] = useState<Provider[] | null>(null);

  const load = useCallback(async () => {
    try {
      setProviders(await api.get<Provider[]>("/providers"));
    } catch (e) {
      if (e instanceof ApiError && e.status === 403) setProviders([]);
      else say(e instanceof Error ? e.message : "Could not load providers.", { bad: true });
    }
  }, [say]);

  useEffect(() => {
    void load();
  }, [load]);

  const allowed = perms?.has("providers.manage");

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">Providers</h1>
        <p className="lede2">
          Where pictures, video and sound are made: a local ComfyUI on your own GPU, or a hosted vendor with your own key.
          Keys are encrypted in your database and never shown again.
        </p>
        <div className="two">
          <div>
            {perms && !allowed ? (
              <EmptyState>Only the workspace owner sets up providers.</EmptyState>
            ) : providers === null ? (
              <p className="muted">Loading…</p>
            ) : (
              providers.map((p) => <ProviderCard key={p.id} provider={p} onChange={(np) => setProviders((ps) => (ps ?? []).map((x) => (x.id === np.id ? np : x)))} onRemoved={load} />)
            )}
            {providers?.some((p) => p.id === "comfyui" && p.loaded) && <ComfyTemplates />}
          </div>
          <aside className="margin">
            <section>
              <h4>Models</h4>
              <p className="hint">Once a provider is set up, its models can be chosen for each step.</p>
              <Link className="btn" href="/settings/models">
                Models
              </Link>
            </section>
            <section>
              <h4>Plugins</h4>
              <p className="hint">
                Providers are plugins installed by whoever runs Studio. One that fails to load is listed with its error and
                does not stop the app.
              </p>
            </section>
          </aside>
        </div>
      </div>
    </WorkspaceShell>
  );
}

function ProviderCard({ provider: p, onChange, onRemoved }: { provider: Provider; onChange: (p: Provider) => void; onRemoved: () => void }) {
  const say = useToast();
  const id = useId();
  const fields = CONFIG_FIELDS[p.id] ?? [];
  const [config, setConfig] = useState<Record<string, string>>({});
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState<"save" | "test" | "remove" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [test, setTest] = useState<ProviderTest | null>(null);
  const acct = p.account;

  useEffect(() => {
    const c: Record<string, string> = {};
    for (const f of fields) c[f.key] = String((acct.config as Record<string, unknown>)?.[f.key] ?? "");
    setConfig(c);
    // fields is derived from the provider id, which does not change for this card
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [acct.config]);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy("save");
    setError(null);
    try {
      const body: { config?: Record<string, string>; secret?: string } = {};
      if (fields.length) body.config = Object.fromEntries(Object.entries(config).map(([k, v]) => [k, v.trim()]));
      if (secret.trim()) body.secret = secret.trim();
      const np = await api.put<Provider>(`/providers/${encodeURIComponent(p.id)}/account`, body);
      setSecret("");
      onChange(np);
      say(`${p.label} saved.`);
    } catch (err) {
      const r = err instanceof ApiError ? refusal(err.body) : {};
      setError(r.message ?? (err instanceof Error ? err.message : "Could not save."));
    } finally {
      setBusy(null);
    }
  };

  const runTest = async () => {
    setBusy("test");
    try {
      setTest(await api.post<ProviderTest>(`/providers/${encodeURIComponent(p.id)}/test`));
    } catch (err) {
      say(err instanceof Error ? err.message : "The test did not run.", { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const remove = async () => {
    setBusy("remove");
    try {
      await api.del(`/providers/${encodeURIComponent(p.id)}/account`);
      setTest(null);
      say(`${p.label} account removed.`);
      onRemoved();
    } catch (err) {
      say(err instanceof Error ? err.message : "Could not remove.", { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const lastTest = test ?? (acct.last_test as ProviderTest | null | undefined) ?? null;

  return (
    <Card
      className="provider"
      data-provider={p.id}
      title={p.label}
      meta={
        !p.loaded ? (
          <Badge tone="bad">failed to load</Badge>
        ) : !p.requires_account ? (
          <Badge>no account needed</Badge>
        ) : acct.configured ? (
          <Badge tone="stamp">set up</Badge>
        ) : (
          <Badge tone="flag">not set up</Badge>
        )
      }
    >
      <div className="facts">
        <span>{p.origin === "builtin" ? "Built in" : p.origin}</span>
        {p.version && <span>version {p.version}</span>}
        {p.supports_cancel && <span>can cancel runs</span>}
      </div>
      {!p.loaded && <p className="err">{p.error}</p>}
      {p.loaded && (
        <form onSubmit={save} noValidate autoComplete="off">
          {fields.map((f) => (
            <Field key={f.key} label={f.label} htmlFor={`${id}-${f.key}`} hint={f.hint}>
              <Input
                id={`${id}-${f.key}`}
                value={config[f.key] ?? ""}
                placeholder={f.placeholder}
                onChange={(e) => setConfig((c) => ({ ...c, [f.key]: e.target.value }))}
              />
            </Field>
          ))}
          <Field
            label="API key"
            htmlFor={`${id}-secret`}
            error={error}
            hint={
              acct.has_secret ? (
                <span className="keyline" data-testid="key-saved">
                  Saved key ends in {acct.secret_last4}. Type a new one to replace it.
                </span>
              ) : p.requires_account ? (
                "Stored encrypted; only its last four characters are shown again."
              ) : (
                "Optional for this provider."
              )
            }
          >
            <Input
              id={`${id}-secret`}
              type="password"
              autoComplete="new-password"
              spellCheck={false}
              value={secret}
              placeholder={acct.has_secret ? `•••• ${acct.secret_last4}` : ""}
              onChange={(e) => setSecret(e.target.value)}
            />
          </Field>
          <div className="row">
            <Button type="submit" variant="primary" busy={busy === "save"} disabled={!fields.length && !secret.trim()}>
              Save
            </Button>
            {acct.configured && (
              <>
                <Button onClick={() => void runTest()} busy={busy === "test"}>
                  Test
                </Button>
                <Button variant="quiet" onClick={() => void remove()} busy={busy === "remove"}>
                  Remove account
                </Button>
              </>
            )}
          </div>
          {lastTest && (
            <p className="small" role="status" style={{ marginTop: 10 }}>
              <Badge tone={lastTest.ok ? "stamp" : "bad"}>{lastTest.ok ? "connected" : "failed"}</Badge> {lastTest.message}
            </p>
          )}
        </form>
      )}
      {p.models.length > 0 && (
        <p className="models">
          Models: {p.models.map((m) => m.label).join(" · ")}
        </p>
      )}
    </Card>
  );
}

function ComfyTemplates() {
  const [rows, setRows] = useState<ComfyWorkflow[] | null>(null);
  useEffect(() => {
    api.get<ComfyWorkflow[]>("/providers/comfyui/workflows").then(setRows, () => setRows([]));
  }, []);
  if (!rows) return null;
  return (
    <Card title="ComfyUI templates" meta={`${rows.length}`} style={{ marginTop: 18 }}>
      <p className="hint small">
        Each template is a ComfyUI workflow with its inputs named, and appears in the catalogue as one model. Built-in templates
        name stock model files; add your own workflow when your GPU box uses other files.
      </p>
      <table className="gen-table">
        <thead>
          <tr>
            <th>Template</th>
            <th>Model</th>
            <th>Operation</th>
            <th>Where from</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((w) => (
            <tr key={`${w.origin}:${w.name}`}>
              <td>{w.label}</td>
              <td className="mono small">{w.model_id}</td>
              <td className="small">{w.operation}</td>
              <td className="small">{w.origin}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}
