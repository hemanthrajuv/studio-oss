// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Script (/p/[id]/script): the screenplay tinted by its revision colour, the rounds (01 draft · 02
// critique · 03 draft…), a Fountain editor that saves each save as a new version with an optional name,
// import and export, the compare view, critiques, approval and Gate B.
// URL: ?v=<version>&mode=read|edit|compare|critique&b=<other version>&c=<critique>

import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import type { WorkVersion, WorkVersionSummary } from "@/lib/writing/api";
import { CritiqueView } from "./CritiqueView";
import { DiffView } from "./DiffView";
import { Screenplay } from "./DocView";
import { FactsPanel } from "./Facts";
import { GateSlot, type GateState } from "./GateSlot";
import { NotesMargin } from "./NotesMargin";
import { useVersionParam } from "./PremisePage";
import { useReadAloud } from "./ReadAloud";
import { RunButton } from "./RunButton";
import { StartSheet } from "./StartSheet";
import { byLine, shortDate, VersionStack } from "./VersionStack";
import { useWriting } from "./WritingShell";

type Mode = "read" | "edit" | "compare" | "critique";

function label(v: { n: number; name: string | null }) {
  return v.name ? `v${v.n} · ${v.name}` : `Version ${v.n}`;
}

export function ScriptPage() {
  const { state, w, reload, projectId } = useWriting();
  const say = useToast();
  const reader = useReadAloud();
  const { params, set } = useVersionParam();
  const [versions, setVersions] = useState<WorkVersionSummary[] | null>(null);
  const [version, setVersion] = useState<WorkVersion | null>(null);
  const [draft, setDraft] = useState("");
  const [name, setName] = useState("");
  const [renaming, setRenaming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);
  const [, setGate] = useState<GateState | null>(null);
  const docRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const item = state.items.find((i) => i.kind === "script");
  const premise = state.items.find((i) => i.kind === "premise");
  const mode = (params?.get("mode") as Mode) || "read";
  const vParam = params?.get("v") ?? null;
  const bParam = params?.get("b") ?? null;
  const cParam = params?.get("c") ?? null;

  const loadVersions = useCallback(async () => {
    if (!state.started) return;
    try {
      setVersions(await w.versions("script"));
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load versions.", { bad: true });
    }
  }, [w, state.started, say]);
  useEffect(() => {
    void loadVersions();
  }, [loadVersions, tick]);

  const sorted = [...(versions ?? [])].sort((a, b) => b.n - a.n);
  const latest = sorted[0] ?? null;
  const currentId = vParam ?? latest?.id ?? null;

  useEffect(() => {
    if (!currentId) {
      setVersion(null);
      return;
    }
    w.version(currentId)
      .then(setVersion)
      .catch((e) => say(e instanceof Error ? e.message : "Could not load the version.", { bad: true }));
  }, [w, currentId, tick, say]);

  const refresh = async () => {
    setTick((t) => t + 1);
    await reload();
  };

  if (!state.started) return <StartSheet />;

  const go = (patch: Record<string, string | null>) => set(patch);
  const startEdit = (from: WorkVersion | null) => {
    setDraft(from?.body ?? "");
    setName("");
    go({ mode: "edit", c: null, b: null });
  };

  const saveHand = async () => {
    setBusy(true);
    try {
      const v = await w.handEdit("script", draft, name.trim() || undefined);
      go({ v: v.id, mode: null });
      await refresh();
      say(`Saved as version ${v.n}${v.name ? ` “${v.name}”` : ""}.`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not save.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const rename = async (vid: string, value: string) => {
    try {
      await w.rename(vid, value.trim() || null);
      setRenaming(null);
      await refresh();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not rename.", { bad: true });
    }
  };

  const importFile = async (files: FileList | null) => {
    const f = files?.[0];
    if (!f) return;
    setBusy(true);
    try {
      const v = await w.importFountain(f);
      go({ v: v.id, mode: null });
      await refresh();
      say(`Imported ${f.name} as version ${v.n}.`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not import.", { bad: true });
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const approve = async () => {
    if (!version) return;
    setBusy(true);
    try {
      await w.approve(version.id);
      await refresh();
      say(`Version ${version.n} approved.`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not approve.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const afterRun = (s: string, kind: "draft" | "critique") => {
    if (s !== "succeeded") return;
    void (async () => {
      // Move to the new draft before refreshing: navigating after the refresh would throw the user out of an
      // edit they started while it loaded.
      if (kind === "draft") go({ v: null, mode: null, c: null, b: null });
      await refresh();
      if (kind === "critique" && version) {
        // open the critique just written (newest first)
        const [latest] = await w.critiques(version.id).catch(() => []);
        if (latest) go({ mode: "critique", c: latest.id });
      }
    })();
  };

  const needsLook = item?.status === "needs_a_look";
  const latestCritique = version ? sorted.find((v) => v.id === version.id)?.critiques?.slice(-1)[0] : undefined;
  const premiseApproved = !!premise?.approved_version_id;

  // ------------------------------------------------------------------ margin
  const margin = (
    <aside className="wr-margin">
      <section data-testid="runs">
        <h4>Model runs</h4>
        {!versions?.length ? (
          <>
            <p className="hint">
              {premiseApproved
                ? "The first draft is written from the approved premise, the chosen logline and the kept facts."
                : "Model drafts start once Gate A has passed. You can write by hand at any time."}
            </p>
            <RunButton action="script_draft" label="Draft the script" variant="primary" run={(m) => w.draftScript(m)} onDone={(s) => afterRun(s, "draft")} />
          </>
        ) : version ? (
          <div className="row" style={{ alignItems: "flex-start", flexDirection: "column" }}>
            <RunButton
              key={`crit-${version.id}`}
              action="critique"
              versionId={version.id}
              label={`Critique version ${version.n}`}
              run={(m) => w.critique(version.id, m)}
              onDone={(s) => afterRun(s, "critique")}
            />
            <RunButton
              key={`rev-${version.id}`}
              action="script_revise"
              versionId={version.id}
              label={`Revise version ${version.n}`}
              title={latestCritique ? "Answers the latest critique and the open notes" : "Answers the open notes"}
              run={(m) => w.reviseScript(version.id, m)}
              onDone={(s) => afterRun(s, "draft")}
            />
          </div>
        ) : null}
      </section>
      {version && mode !== "edit" && (
        <section data-testid="approval">
          <h4>Approval</h4>
          {version.approved ? (
            <p className="hint">Version {version.n} is the approved script.</p>
          ) : (
            <>
              <p className="hint">
                {item?.approved_n ? `Version ${item.approved_n} is approved now. ` : ""}
                Gate B needs an approved script that does not need a look.
              </p>
              <Button variant="stamp" onClick={approve} busy={busy}>
                Approve version {version.n}
              </Button>
            </>
          )}
        </section>
      )}
      <GateSlot stageKind="script" refreshKey={tick} onState={setGate} />
      {version?.changes && mode === "read" && (
        <section data-testid="changes">
          <h4>What this version does</h4>
          <ul className="notes">
            {version.changes
              .split("\n")
              .map((l) => l.replace(/^\s*[-*\d.)]+\s*/, "").trim())
              .filter(Boolean)
              .map((l, i) => (
                <li key={i}>{l}</li>
              ))}
          </ul>
        </section>
      )}
      {version && mode === "read" && <NotesMargin versionId={version.id} refreshKey={tick} />}
      <section>
        <h4>Fountain files</h4>
        <div className="row">
          <input ref={fileRef} type="file" accept=".fountain,.txt,text/plain" className="sr-only" id="fountain-file" aria-label="Import a Fountain file" onChange={(e) => importFile(e.target.files)} />
          <Button size="small" onClick={() => fileRef.current?.click()} busy={busy}>
            Import .fountain
          </Button>
          {version && (
            <a className="btn small" href={w.fountainUrl(version.id)} download>
              Export version {version.n}
            </a>
          )}
        </div>
      </section>
      {mode === "read" && <FactsPanel refreshKey={tick} />}
    </aside>
  );

  // ------------------------------------------------------------------ rail
  const rail = (
    <div>
      <VersionStack
        title="Rounds"
        versions={versions ?? []}
        current={currentId}
        currentCritique={mode === "critique" ? cParam : null}
        onPick={(id) => go({ v: id, mode: null, c: null, b: null })}
        onPickCritique={(vid, cid) => go({ v: vid, mode: "critique", c: cid, b: null })}
      />
      {versions && versions.length > 0 && (
        <Button size="small" variant="quiet" onClick={() => startEdit(version)} style={{ marginTop: 10 }}>
          + Write a new version
        </Button>
      )}
    </div>
  );

  if (mode === "critique" && cParam && version)
    return (
      <div data-testid="script-page">
        <div className="row" style={{ maxWidth: 1144, margin: "0 auto 14px" }}>
          <Button size="small" variant="quiet" onClick={() => go({ mode: null, c: null })}>
            ← Back to version {version.n}
          </Button>
        </div>
        <div className="desk" style={{ gridTemplateColumns: "190px minmax(0, 1fr)" }}>
          {rail}
          <CritiqueView critiqueId={cParam} version={version} onFactsChanged={() => setTick((t) => t + 1)} />
        </div>
      </div>
    );

  const tint = version?.colour ? `var(--rev-${version.colour})` : undefined;

  return (
    <div className="desk" data-testid="script-page">
      {rail}
      <article className={mode === "read" ? "page tint" : "page"} style={{ ["--tint" as string]: tint }} aria-label="Script">
        {mode === "edit" ? (
          <>
            <div className="page-head">
              <span>
                <b>Script</b> · {version ? `new version from version ${version.n}` : "first version, by hand"}
              </span>
            </div>
            <div className="field-line">
              <label htmlFor="version-name">Name (optional)</label>
              <input id="version-name" type="text" placeholder="Table read" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <label className="sr-only" htmlFor="script-editor">
              Fountain text
            </label>
            <textarea id="script-editor" className="editor" spellCheck={false} value={draft} onChange={(e) => setDraft(e.target.value)} />
            <div className="row">
              <Button variant="primary" onClick={saveHand} busy={busy} disabled={!draft.trim() || draft === version?.body}>
                Save as new version
              </Button>
              <Button variant="quiet" onClick={() => go({ mode: null })}>
                Cancel
              </Button>
            </div>
          </>
        ) : !version ? (
          <div className="blank">
            <p>No script yet.</p>
            <p>
              {premiseApproved ? "Draft it from the approved premise, " : "Once Gate A passes the model can draft it; until then you can "}
              write it by hand in Fountain, or import a .fountain file.
            </p>
            <Button onClick={() => startEdit(null)}>Write by hand</Button>
          </div>
        ) : mode === "compare" ? (
          <>
            <div className="page-head">
              <span>
                <b>Compare</b>
              </span>
              <span className="page-tools">
                <label className="sr-only" htmlFor="compare-a">
                  Earlier version
                </label>
                <select id="compare-a" className="sel" value={version.id} onChange={(e) => go({ v: e.target.value })}>
                  {sorted.map((v) => (
                    <option key={v.id} value={v.id}>
                      {label(v)}
                    </option>
                  ))}
                </select>
                <span>→</span>
                <label className="sr-only" htmlFor="compare-b">
                  Later version
                </label>
                <select id="compare-b" className="sel" value={bParam ?? ""} onChange={(e) => go({ b: e.target.value })}>
                  <option value="">choose…</option>
                  {sorted.map((v) => (
                    <option key={v.id} value={v.id}>
                      {label(v)}
                    </option>
                  ))}
                </select>
                <Button size="small" variant="quiet" onClick={() => go({ mode: null, b: null })}>
                  Close
                </Button>
              </span>
            </div>
            {bParam ? (
              <DiffView
                a={version.id}
                b={bParam}
                aLabel={label(version)}
                bLabel={label(sorted.find((v) => v.id === bParam) ?? { n: 0, name: "?" })}
              />
            ) : (
              <p className="hint">Choose a version to compare version {version.n} with.</p>
            )}
          </>
        ) : (
          <>
            <div className="page-head">
              <span>
                <b>Script</b> · version {version.n}
                {version.round != null && ` · round ${String(version.round).padStart(2, "0")}`}
                {version.colour && ` · ${version.colour} pages`} ·{" "}
                {renaming === version.id ? (
                  <input
                    autoFocus
                    aria-label="Version name"
                    defaultValue={version.name ?? ""}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void rename(version.id, (e.target as HTMLInputElement).value);
                      if (e.key === "Escape") setRenaming(null);
                    }}
                    onBlur={(e) => rename(version.id, e.target.value)}
                  />
                ) : (
                  <button type="button" className="btn quiet small" style={{ padding: 0 }} onClick={() => setRenaming(version.id)} title="Name this version">
                    {version.name ? `“${version.name}”` : "name it"}
                  </button>
                )}{" "}
                · {byLine(version)} · {shortDate(version.created_at)}
              </span>
              <span className="page-tools">
                <Button
                  size="small"
                  variant="quiet"
                  onClick={() => reader.listen({ projectId, docType: "version", docId: version.id, root: docRef.current })}
                >
                  ▶ Listen
                </Button>
                <Button size="small" variant="quiet" onClick={() => startEdit(version)}>
                  Edit
                </Button>
                {sorted.length > 1 && (
                  <Button
                    size="small"
                    variant="quiet"
                    onClick={() => {
                      const other = sorted.find((v) => v.id !== version.id && v.n > version.n) ?? sorted.find((v) => v.id !== version.id);
                      const [a, b] = other && other.n < version.n ? [other.id, version.id] : [version.id, other?.id ?? null];
                      go({ mode: "compare", v: a, b });
                    }}
                  >
                    Compare
                  </Button>
                )}
              </span>
            </div>
            {version.approved && (
              <div className="stamp-mark" data-testid="approved-stamp">
                APPROVED
                <small>
                  {item?.approved_by?.name ?? ""}
                  {item?.approved_at ? ` · ${shortDate(item.approved_at)}` : ""}
                </small>
              </div>
            )}
            {needsLook && version.id === latest?.id && (
              <div className="flag-tab" data-testid="needs-a-look">
                Needs a look{item?.needs_a_look_reason ? `: ${item.needs_a_look_reason}` : ": the premise changed since this draft"}
              </div>
            )}
            <Screenplay
              ref={docRef}
              body={version.body}
              idPrefix="s-"
              onListenFrom={(line) => reader.listen({ projectId, docType: "version", docId: version.id, root: docRef.current, line })}
            />
          </>
        )}
      </article>
      {margin}
    </div>
  );
}
