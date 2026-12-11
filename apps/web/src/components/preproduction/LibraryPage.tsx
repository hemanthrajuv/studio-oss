// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Asset library: characters, locations and props, company-wide or a project's own, with their states.
// `/library` shows the company library; `/p/{pid}/library` shows what a project can use (its own assets,
// the company-wide ones and the ones it already uses). Each asset opens on its own page (AssetPage).

import "./prepro.css";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { MediaImg } from "@/components/generation/MediaImg";
import { useToast } from "@/components/Toast";
import { libraryApi, type AssetKind, type LibraryAsset } from "@/lib/preproduction/api";
import { useCan } from "@/lib/session/useCan";

const KINDS: { kind: AssetKind; plural: string; one: string }[] = [
  { kind: "character", plural: "Characters", one: "character" },
  { kind: "location", plural: "Locations", one: "location" },
  { kind: "prop", plural: "Props", one: "prop" },
];

export const assetHref = (id: string, projectId?: string) =>
  projectId ? `/p/${encodeURIComponent(projectId)}/library/${encodeURIComponent(id)}` : `/library/${encodeURIComponent(id)}`;

export function LibraryPage({ projectId }: { projectId?: string }) {
  const say = useToast();
  const canEdit = useCan("content.edit", projectId);
  const [kind, setKind] = useState<AssetKind | "">("");
  const [scope, setScope] = useState<"" | "company" | "project">("");
  const [tag, setTag] = useState("");
  const [q, setQ] = useState("");
  const [assets, setAssets] = useState<LibraryAsset[] | null>(null);
  const [newKind, setNewKind] = useState<AssetKind>("character");
  const [newName, setNewName] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setAssets(await libraryApi.list({ kind: kind || undefined, scope: scope || undefined, tag: tag.trim() || undefined, q: q.trim() || undefined, projectId }));
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load the library.", { bad: true });
      setAssets([]);
    }
  }, [kind, scope, tag, q, projectId, say]);

  useEffect(() => {
    const t = setTimeout(load, 200);
    return () => clearTimeout(t);
  }, [load]);

  const add = async (e: FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    setBusy(true);
    try {
      const a = await libraryApi.create(newKind, newName.trim(), projectId ?? null);
      setNewName("");
      say(`Added the ${a.kind} ${a.display_name}.`);
      await load();
    } catch (err) {
      say(err instanceof Error ? err.message : "Could not add it.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  // states sit under their base asset
  const grouped = useMemo(() => {
    const list = assets ?? [];
    const byBase = new Map<string, LibraryAsset[]>();
    for (const a of list) if (a.base_asset_id) byBase.set(a.base_asset_id, [...(byBase.get(a.base_asset_id) ?? []), a]);
    const bases = list.filter((a) => !a.base_asset_id || !list.some((b) => b.id === a.base_asset_id));
    return KINDS.map((k) => ({ ...k, items: bases.filter((a) => a.kind === k.kind).map((a) => ({ a, states: byBase.get(a.id) ?? [] })) })).filter(
      (g) => g.items.length,
    );
  }, [assets]);

  return (
    <div className="pp" data-testid="library-page">
      <div className="desk full">
        <article className="page">
          <h1 className="title">Library</h1>
          <p className="lede">
            {projectId
              ? "The characters, locations and props this project can use: its own, and the company library's."
              : "The company library: characters, locations and props every project can use."}
          </p>

          <div className="filters">
            <div className="field">
              <label htmlFor="lib-kind">Kind</label>
              <select id="lib-kind" className="input" value={kind} onChange={(e) => setKind(e.target.value as AssetKind | "")}>
                <option value="">All</option>
                {KINDS.map((k) => (
                  <option key={k.kind} value={k.kind}>
                    {k.plural}
                  </option>
                ))}
              </select>
            </div>
            {projectId && (
              <div className="field">
                <label htmlFor="lib-scope">Scope</label>
                <select id="lib-scope" className="input" value={scope} onChange={(e) => setScope(e.target.value as "" | "company" | "project")}>
                  <option value="">Both</option>
                  <option value="project">This project</option>
                  <option value="company">Company</option>
                </select>
              </div>
            )}
            <div className="field">
              <label htmlFor="lib-tag">Tag</label>
              <input id="lib-tag" className="input" value={tag} onChange={(e) => setTag(e.target.value)} placeholder="e.g. miner" />
            </div>
            <div className="field">
              <label htmlFor="lib-q">Search</label>
              <input id="lib-q" className="input" type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name or state" />
            </div>
          </div>

          {assets === null ? (
            <div aria-busy="true" />
          ) : !grouped.length ? (
            <EmptyState>{kind || tag || q ? "Nothing matches these filters." : "The library is empty."}</EmptyState>
          ) : (
            grouped.map((g) => (
              <section key={g.kind} aria-label={g.plural}>
                <h3 className="sec">{g.plural}</h3>
                <div className="assets">
                  {g.items.map(({ a, states }) => (
                    <Link key={a.id} className="asset" href={assetHref(a.id, projectId)} data-asset={a.display_name}>
                      <div className="img">
                        <MediaImg id={a.cover_media_id} alt={a.display_name} />
                      </div>
                      <div className="body">
                        <b>{a.name}</b>
                        <div className="hint" style={{ margin: "2px 0 0" }}>
                          {a.scope === "company" ? "Company" : "This project"}
                          {states.length > 0 && ` · ${states.length} state${states.length === 1 ? "" : "s"}: ${states.map((s) => s.state).join(", ")}`}
                        </div>
                        {a.tags.length > 0 && (
                          <div className="tags">
                            {a.tags.map((t) => (
                              <span key={t} className="tag">
                                {t}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    </Link>
                  ))}
                </div>
              </section>
            ))
          )}
        </article>
      </div>

      {canEdit && (
        <div className="desk full" style={{ marginTop: 18 }}>
          <form className="page" onSubmit={add} aria-label="Add to the library" style={{ display: "flex", gap: 10, alignItems: "end", flexWrap: "wrap" }}>
            <div className="field">
              <label htmlFor="new-kind">Add a</label>
              <select id="new-kind" className="input" value={newKind} onChange={(e) => setNewKind(e.target.value as AssetKind)}>
                {KINDS.map((k) => (
                  <option key={k.kind} value={k.kind}>
                    {k.one}
                  </option>
                ))}
              </select>
            </div>
            <div className="field" style={{ flex: 1, minWidth: 200 }}>
              <label htmlFor="new-name">Name</label>
              <input id="new-name" className="input" value={newName} onChange={(e) => setNewName(e.target.value)} />
            </div>
            <Button type="submit" variant="primary" busy={busy} disabled={!newName.trim()}>
              Add {projectId ? "to this project" : "to the company library"}
            </Button>
          </form>
        </div>
      )}
    </div>
  );
}
