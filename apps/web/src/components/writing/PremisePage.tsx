// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Premise (/p/[id]/premise): the premise page in the house shape, its version rail, notes in the margin,
// a revise run with its quote, hand edits saved as new versions, approval and Gate A.

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import type { WorkVersion, WorkVersionSummary } from "@/lib/writing/api";
import { Prose } from "./DocView";
import { FactsPanel } from "./Facts";
import { GateSlot, type GateState } from "./GateSlot";
import { NotesMargin } from "./NotesMargin";
import { useReadAloud } from "./ReadAloud";
import { RunButton } from "./RunButton";
import { BriefEditor, StartSheet } from "./StartSheet";
import { byLine, shortDate, VersionStack } from "./VersionStack";
import { useWriting } from "./WritingShell";

export function useVersionParam(key = "v") {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const set = useCallback(
    (patch: Record<string, string | null>) => {
      const q = new URLSearchParams(params?.toString());
      for (const [k, v] of Object.entries(patch)) {
        if (v == null) q.delete(k);
        else q.set(k, v);
      }
      router.replace(`${pathname}?${q.toString()}`, { scroll: false });
    },
    [params, router, pathname],
  );
  return { value: params?.get(key) ?? null, params, set };
}

export function PremisePage() {
  const { state, w, reload, solo, projectId } = useWriting();
  const say = useToast();
  const reader = useReadAloud();
  const { value: vParam, set } = useVersionParam();
  const [versions, setVersions] = useState<WorkVersionSummary[] | null>(null);
  const [version, setVersion] = useState<WorkVersion | null>(null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [gate, setGate] = useState<GateState | null>(null);
  const [tick, setTick] = useState(0);
  const docRef = useRef<HTMLDivElement>(null);

  const item = state.items.find((i) => i.kind === "premise");
  const loadVersions = useCallback(async () => {
    if (!state.started) return;
    try {
      setVersions(await w.versions("premise"));
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load versions.", { bad: true });
    }
  }, [w, state.started, say]);

  useEffect(() => {
    void loadVersions();
  }, [loadVersions, tick]);

  const latest = versions?.length ? [...versions].sort((a, b) => b.n - a.n)[0] : null;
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

  const fromScript = state.entry === "script";
  const isLatest = version && latest && version.id === latest.id;

  const saveHand = async () => {
    setBusy(true);
    try {
      const v = await w.handEdit("premise", draft);
      setEditing(false);
      set({ v: v.id });
      await refresh();
      say(`Saved as version ${v.n}.`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not save.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const approve = async (passGate: boolean) => {
    if (!version) return;
    setBusy(true);
    try {
      await w.approve(version.id, passGate);
      await refresh();
      say(passGate ? `Version ${version.n} approved and Gate A passed.` : `Version ${version.n} approved.`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not approve.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const runLabel = !versions?.length ? (fromScript ? "Draw the premise out of the script" : "Write the premise") : "Revise";

  return (
    <div className="desk" data-testid="premise-page">
      <VersionStack
        versions={versions ?? []}
        current={currentId}
        onPick={(id) => {
          setEditing(false);
          set({ v: id });
        }}
      />
      <article className="page" aria-label="Premise">
        {editing && (
          <>
            {!version && (
              <div className="page-head">
                <span>
                  <b>Premise</b> · written by hand
                </span>
              </div>
            )}
            <label className="sr-only" htmlFor="premise-editor">
              Premise text
            </label>
            <textarea id="premise-editor" className="editor proseedit" value={draft} onChange={(e) => setDraft(e.target.value)} />
            <div className="row">
              <Button variant="primary" onClick={saveHand} busy={busy} disabled={!draft.trim() || draft === version?.body}>
                Save as new version
              </Button>
              <Button variant="quiet" onClick={() => setEditing(false)}>
                Cancel
              </Button>
            </div>
          </>
        )}
        {version ? (
          <>
            <div className="page-head">
              <span>
                <b>Premise</b> · version {version.n}
                {version.name ? ` · ${version.name}` : ""} · {byLine(version)} · {shortDate(version.created_at)}
              </span>
              <span className="page-tools">
                {!editing && (
                  <Button
                    size="small"
                    variant="quiet"
                    onClick={() => reader.listen({ projectId, docType: "version", docId: version.id, root: docRef.current })}
                  >
                    ▶ Listen
                  </Button>
                )}
                {!editing && (
                  <Button size="small" variant="quiet" onClick={() => (setDraft(version.body), setEditing(true))}>
                    Edit by hand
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
            {!editing && (
              <Prose
                ref={docRef}
                body={version.body}
                idPrefix="p-"
                onListenFrom={(line) => reader.listen({ projectId, docType: "version", docId: version.id, root: docRef.current, line })}
              />
            )}
          </>
        ) : editing ? null : (
          <div className="blank">
            {fromScript ? (
              <p>Your script is version 1. Next: draw the premise out of it, so the film's ache and shape are written down.</p>
            ) : (
              <>
                <p>The idea:</p>
                <blockquote className="prose" style={{ fontStyle: "italic" }}>
                  {state.idea_text}
                </blockquote>
                <p>Next: write the premise.</p>
              </>
            )}
            {state.chosen_logline && (
              <p className="hint">
                Chosen logline: <i>{state.chosen_logline.text}</i>
              </p>
            )}
          </div>
        )}
      </article>
      <aside className="wr-margin">
        <section>
          <h4>{versions?.length ? "Next version" : "First version"}</h4>
          {versions?.length ? (
            <p className="hint">Rewrites the whole page from version {version?.n}, answering its open notes and keeping what works.</p>
          ) : (
            <p className="hint">The model writes the premise in the house shape: the ache, send test, logline, irony engine and the rest.</p>
          )}
          <RunButton
            key={version?.id ?? "first"}
            action="premise"
            versionId={version?.id}
            label={runLabel}
            variant={versions?.length ? "default" : "primary"}
            run={(max) => w.runPremise(max, version?.id)}
            onDone={(s) => {
              if (s === "succeeded") {
                set({ v: null });
                void refresh();
              }
            }}
          />
          {!versions?.length && (
            <Button
              size="small"
              variant="quiet"
              onClick={() => {
                setDraft("");
                setEditing(true);
              }}
              style={{ marginTop: 6 }}
            >
              Or write it yourself
            </Button>
          )}
        </section>
        {version && (
          <section data-testid="approval">
            <h4>Approval</h4>
            {version.approved ? (
              <p className="hint">Version {version.n} is the approved premise.</p>
            ) : (
              <>
                <p className="hint">
                  {item?.approved_n ? `Version ${item.approved_n} is approved now. ` : ""}
                  Approving points Gate A at version {version.n}
                  {isLatest ? "" : " (not the latest)"}.
                </p>
                <div className="row">
                  {solo ? (
                    <Button
                      variant="stamp"
                      onClick={() => approve(!gate?.passed && !!gate?.allTicked)}
                      busy={busy}
                      title={gate && !gate.allTicked ? "Tick every Gate A box to pass the gate in the same step" : undefined}
                    >
                      {gate && !gate.passed && gate.allTicked ? "Approve and pass Gate A" : `Approve version ${version.n}`}
                    </Button>
                  ) : (
                    <Button variant="stamp" onClick={() => approve(false)} busy={busy}>
                      Approve version {version.n}
                    </Button>
                  )}
                </div>
              </>
            )}
          </section>
        )}
        <GateSlot stageKind="premise" refreshKey={tick} onState={setGate} />
        {version && <NotesMargin versionId={version.id} refreshKey={tick} />}
        <BriefEditor />
        <FactsPanel refreshKey={tick} />
      </aside>
    </div>
  );
}
