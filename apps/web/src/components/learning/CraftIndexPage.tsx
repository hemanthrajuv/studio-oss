// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./learning.css";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useId, useState, type FormEvent } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Input } from "@/components/Input";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api } from "@/lib/api/client";
import { enc, type PackHit, type PackRow } from "@/lib/api/learning";

const KINDS = ["preset", "rubric", "prompt", "scenario", "benchmark", "note"];

/** The craft index: search every installed pack entry; each hit opens its entry page. */
export function CraftIndexPage() {
  const id = useId();
  const router = useRouter();
  const params = useSearchParams();
  const q0 = params.get("q") ?? "";
  const kind = params.get("kind") ?? "";
  const [q, setQ] = useState(q0);
  const [hits, setHits] = useState<PackHit[] | null>(null);
  const [packs, setPacks] = useState<PackRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.get<PackRow[]>("/packs").then(setPacks, () => setPacks([]));
  }, []);

  useEffect(() => {
    setQ(q0);
    if (!q0.trim()) {
      setHits(null);
      return;
    }
    let live = true;
    setError(null);
    api
      .get<PackHit[]>(`/packs/search?q=${enc(q0)}${kind ? `&kind=${enc(kind)}` : ""}`)
      .then((r) => live && setHits(r), (e) => live && setError(e instanceof Error ? e.message : "Search failed."));
    return () => {
      live = false;
    };
  }, [q0, kind]);

  const go = (nq: string, nk: string) => {
    const sp = new URLSearchParams();
    if (nq.trim()) sp.set("q", nq.trim());
    if (nk) sp.set("kind", nk);
    router.replace(`/packs${sp.size ? `?${sp}` : ""}`);
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    go(q, kind);
  };

  return (
    <WorkspaceShell>
      <div className="wide">
        <h1 className="big">Craft index</h1>
        <p className="lede2">
          Presets, rubrics, prompt templates and notes from the installed packs. Every entry cites where its advice comes from.
        </p>
        <div className="two">
          <div>
            <form className="row" onSubmit={submit} role="search" style={{ marginBottom: 12 }}>
              <label htmlFor={`${id}-q`} className="sr-only">
                Search the craft index
              </label>
              <Input id={`${id}-q`} value={q} placeholder="gaze, low angle, two-shot…" onChange={(e) => setQ(e.target.value)} style={{ flex: 1 }} />
              <Button type="submit" variant="primary">
                Search
              </Button>
            </form>
            <div className="ll-filters" aria-label="Kind">
              <button type="button" aria-pressed={!kind} onClick={() => go(q0, "")}>
                All kinds
              </button>
              {KINDS.map((k) => (
                <button type="button" key={k} aria-pressed={kind === k} onClick={() => go(q0, k)}>
                  {k}
                </button>
              ))}
            </div>
            {error && <p className="err">{error}</p>}
            {hits === null ? (
              <p className="muted">Search for a word or a phrase.</p>
            ) : hits.length === 0 ? (
              <p className="muted">Nothing matches “{q0}”.</p>
            ) : (
              <ul className="hits" data-testid="craft-hits">
                {hits.map((h) => (
                  <li key={`${h.pack}/${h.entry_id}`}>
                    <Link href={`/packs/${enc(h.pack)}/${enc(h.entry_id)}`}>
                      <b>{h.title}</b> <Badge>{h.kind}</Badge> <span className="small muted">{h.pack}</span>
                      <span className="snip">{h.snippet.replace(/[«»]/g, "")}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <aside className="margin">
            <Card title="Installed packs" meta={packs ? `${packs.length}` : undefined}>
              {!packs ? (
                <p className="muted small">Loading…</p>
              ) : (
                <table className="ledger" data-testid="packs">
                  <tbody>
                    {packs.map((p) => (
                      <tr key={p.name}>
                        <td>
                          <b>{p.name}</b>
                          <div className="small muted">
                            {p.version ? `v${p.version} · ` : ""}
                            {p.licence ?? "no licence"}
                          </div>
                          {p.status !== "ok" && <div className="small err">{p.error}</div>}
                        </td>
                        <td className="num">{p.status === "ok" ? p.entries : <Badge tone="bad">invalid</Badge>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>
          </aside>
        </div>
      </div>
    </WorkspaceShell>
  );
}
