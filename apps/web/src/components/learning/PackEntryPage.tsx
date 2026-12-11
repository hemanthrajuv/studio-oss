// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./learning.css";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Badge } from "@/components/Badge";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import { enc, sourcesOf, type PackEntry } from "@/lib/api/learning";

type Criterion = { key?: string; id?: string; name?: string; how?: string; question?: string; guidance?: string; weight?: number; critical?: boolean };

/** One craft-index entry: its text, the pack it ships in, the licence and every source it cites. */
export function PackEntryPage({ pack, entry }: { pack: string; entry: string }) {
  const [e, setE] = useState<PackEntry | null>(null);
  const [missing, setMissing] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setE(null);
    setMissing(null);
    api.get<PackEntry>(`/packs/${enc(pack)}/entries/${enc(entry)}`).then(
      (r) => live && setE(r),
      (err) => live && setMissing(err instanceof ApiError && err.status === 404 ? "This entry is not in any installed pack." : String(err.message ?? err)),
    );
    return () => {
      live = false;
    };
  }, [pack, entry]);

  return (
    <WorkspaceShell>
      <div className="wide ll-entry">
        <p className="small muted">
          <Link href="/packs">Craft index</Link> · {pack}
        </p>
        {missing ? (
          <EmptyState action={<Link className="btn" href="/packs">Search the craft index</Link>}>
            {missing}
          </EmptyState>
        ) : !e ? (
          <p className="muted">Loading…</p>
        ) : (
          <>
            <h1 className="big">{e.title}</h1>
            <p className="lede2">
              <Badge>{e.kind}</Badge> <span className="mono">{e.entry_id}</span>
            </p>
            <div className="two">
              <Card title="Entry" meta={e.kind}>
                <EntryBody entry={e} />
              </Card>
              <aside className="margin">
                <section>
                  <h4>Pack</h4>
                  <dl>
                    <dt>Pack</dt>
                    <dd data-testid="entry-pack">
                      {e.pack} <span className="muted">v{e.pack_version}</span>
                    </dd>
                    <dt>Licence</dt>
                    <dd data-testid="entry-licence">{e.licence}</dd>
                  </dl>
                </section>
                <section>
                  <h4>Sources</h4>
                  {e.sources.length === 0 ? (
                    <p className="hint">No sources listed.</p>
                  ) : (
                    <ol className="sources" data-testid="entry-sources">
                      {sourcesOf(e.sources).map((s, i) => (
                        <li key={i}>
                          {s.url ? (
                            <a href={s.url} target="_blank" rel="noreferrer noopener">
                              {s.title || s.url}
                            </a>
                          ) : (
                            s.title
                          )}
                          {s.note && <div className="small muted">{s.note}</div>}
                          {s.accessed && <div className="small muted">opened {s.accessed}</div>}
                        </li>
                      ))}
                    </ol>
                  )}
                </section>
                <section>
                  <h4>Where this comes from</h4>
                  <p className="hint">
                    The craft index is rebuilt from the installed pack files only. To change an entry, change its pack.
                  </p>
                </section>
              </aside>
            </div>
          </>
        )}
      </div>
    </WorkspaceShell>
  );
}

const SHOWN = new Set(["id", "kind", "title", "sources", "text", "phrase", "why", "criteria", "group", "label", "variables"]);

function EntryBody({ entry }: { entry: PackEntry }) {
  const b = entry.body as Record<string, unknown>;
  const criteria = Array.isArray(b.criteria) ? (b.criteria as Criterion[]) : null;
  const rest = Object.entries(b).filter(([k, v]) => !SHOWN.has(k) && v != null && v !== "" && !(Array.isArray(v) && v.length === 0));
  return (
    <div data-testid="entry-body">
      {typeof b.group === "string" && (
        <p className="small muted">
          {String(b.group)}
          {typeof b.label === "string" ? ` · ${b.label}` : ""}
        </p>
      )}
      {typeof b.phrase === "string" && <pre>{b.phrase}</pre>}
      {typeof b.text === "string" && <pre>{b.text}</pre>}
      {typeof b.why === "string" && <p>{b.why}</p>}
      {Array.isArray(b.variables) && b.variables.length > 0 && (
        <p className="small">
          Variables: <span className="mono">{(b.variables as unknown[]).map((v) => (typeof v === "string" ? v : (v as { name?: string }).name)).join(", ")}</span>
        </p>
      )}
      {criteria && (
        <div className="table-wrap">
          <table className="ledger">
            <thead>
              <tr>
                <th>Criterion</th>
                <th>How to judge</th>
                <th className="num">Weight</th>
              </tr>
            </thead>
            <tbody>
              {criteria.map((c, i) => (
                <tr key={c.key ?? c.id ?? i}>
                  <td>
                    <b>{c.name ?? c.key ?? c.id}</b>
                    {c.critical && (
                      <>
                        {" "}
                        <Badge tone="flag">critical</Badge>
                      </>
                    )}
                  </td>
                  <td className="small">{c.how ?? c.question ?? c.guidance}</td>
                  <td className="num">{c.weight ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {rest.length > 0 && (
        <dl>
          {rest.map(([k, v]) => (
            <EntryField key={k} k={k} v={v} />
          ))}
        </dl>
      )}
    </div>
  );
}

function EntryField({ k, v }: { k: string; v: unknown }) {
  return (
    <>
      <dt>{k.replace(/_/g, " ")}</dt>
      <dd className={typeof v === "object" ? "mono small" : undefined}>{typeof v === "object" ? JSON.stringify(v) : String(v)}</dd>
    </>
  );
}
