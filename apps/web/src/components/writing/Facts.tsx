// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Story facts: decided (our choice), true (how the world works) and open on purpose (never answered).
// Only kept facts are canon. FactsPanel sits in the margin of every writing page; FactsBoard is the
// full /p/[id]/facts page with proposed / kept / skipped tabs, editing and history.

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { useToast } from "@/components/Toast";
import type { Fact, FactEvent, FactKind, FactStatus } from "@/lib/writing/api";
import { shortDate } from "./VersionStack";
import { useWriting } from "./WritingShell";

export const KIND_LABEL: Record<FactKind, string> = { decided: "Decided", true: "True", open: "Open on purpose" };
const KINDS: FactKind[] = ["decided", "true", "open"];

export function useFacts(refreshKey?: unknown) {
  const { w } = useWriting();
  const [facts, setFacts] = useState<Fact[] | null>(null);
  const load = useCallback(async () => {
    try {
      setFacts(await w.facts());
    } catch {
      setFacts([]);
    }
  }, [w]);
  useEffect(() => {
    void load();
  }, [load, refreshKey]);
  return { facts, reload: load };
}

function FactRow({ f, onChanged, wide }: { f: Fact; onChanged: () => void; wide?: boolean }) {
  const { w } = useWriting();
  const say = useToast();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(f.text);
  const [hist, setHist] = useState<FactEvent[] | null>(null);

  const patch = async (p: Parameters<typeof w.patchFact>[1]) => {
    try {
      await w.patchFact(f.id, p);
      onChanged();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not change the fact.", { bad: true });
    }
  };
  const showHistory = async () => {
    try {
      setHist(await w.factHistory(f.id));
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load the history.", { bad: true });
    }
  };

  return (
    <li className={`fact ${f.status}`} data-fact={f.id} data-kind={f.kind} data-status={f.status}>
      {editing ? (
        <>
          <textarea className="note" aria-label="Fact text" value={text} onChange={(e) => setText(e.target.value)} />
          <div className="row">
            <Button
              size="small"
              onClick={async () => {
                await patch({ text });
                setEditing(false);
              }}
            >
              Save
            </Button>
            <Button size="small" variant="quiet" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </>
      ) : (
        <p>{f.text}</p>
      )}
      <div className="row">
        <select aria-label="Kind" value={f.kind} onChange={(e) => patch({ kind: e.target.value as FactKind })}>
          {KINDS.map((k) => (
            <option key={k} value={k}>
              {KIND_LABEL[k]}
            </option>
          ))}
        </select>
        {f.status !== "kept" && (
          <Button size="small" variant="stamp" onClick={() => patch({ status: "kept" })}>
            Keep
          </Button>
        )}
        {f.status !== "skipped" && (
          <Button size="small" variant="quiet" onClick={() => patch({ status: "skipped" })}>
            Skip
          </Button>
        )}
        {wide && !editing && (
          <Button size="small" variant="quiet" onClick={() => (setText(f.text), setEditing(true))}>
            Edit
          </Button>
        )}
        {wide && (
          <Button size="small" variant="quiet" onClick={showHistory}>
            History
          </Button>
        )}
      </div>
      <small>
        {f.where ? `${f.where} · ` : ""}
        {f.source ? `source: ${f.source} · ` : ""}
        {f.origin_label ?? (f.origin_type === "hand" ? "added by hand" : `from a ${f.origin_type}`)}
      </small>
      {hist && (
        <Dialog open onClose={() => setHist(null)} title="Fact history">
          <ul className="history" data-testid="fact-history">
            {hist.length === 0 && <li>No changes yet.</li>}
            {hist.map((h) => (
              <li key={h.id}>
                <b>{h.field}</b>: {h.old != null && <del>{h.old}</del>} → {h.new}
                <br />
                <small>
                  {h.by?.name ?? "someone"} · {new Date(h.at).toLocaleString()}
                </small>
              </li>
            ))}
          </ul>
          <div className="row" style={{ marginTop: 14 }}>
            <Button onClick={() => setHist(null)}>Close</Button>
          </div>
        </Dialog>
      )}
    </li>
  );
}

/** Margin panel: proposed facts to review, then the kept canon grouped by kind. */
export function FactsPanel({ refreshKey }: { refreshKey?: unknown }) {
  const { projectId } = useWriting();
  const { facts, reload } = useFacts(refreshKey);
  if (!facts) return null;
  const proposed = facts.filter((f) => f.status === "proposed");
  const kept = facts.filter((f) => f.status === "kept");
  return (
    <section data-testid="facts-panel">
      <h4>Story facts</h4>
      {proposed.length > 0 && (
        <>
          <div className="fgroup">To review · {proposed.length}</div>
          <ul className="factlist">
            {proposed.slice(0, 6).map((f) => (
              <FactRow key={f.id} f={f} onChanged={reload} />
            ))}
          </ul>
        </>
      )}
      {KINDS.map((k) => {
        const xs = kept.filter((f) => f.kind === k);
        if (!xs.length) return null;
        return (
          <div key={k} data-group={`kept-${k}`}>
            <div className="fgroup">{KIND_LABEL[k]}</div>
            <ul className="notes">
              {xs.map((f) => (
                <li key={f.id} data-fact={f.id}>
                  {f.text}
                </li>
              ))}
            </ul>
          </div>
        );
      })}
      {!facts.length && <p className="hint">No facts yet. Drafts and critiques propose them.</p>}
      <a className="btn quiet small" href={`/p/${encodeURIComponent(projectId)}/facts`}>
        All facts →
      </a>
    </section>
  );
}

export function FactsBoard() {
  const { w } = useWriting();
  const say = useToast();
  const [tab, setTab] = useState<FactStatus>("kept");
  const { facts, reload } = useFacts();
  const [text, setText] = useState("");
  const [kind, setKind] = useState<FactKind>("decided");
  const [where, setWhere] = useState("");
  const [source, setSource] = useState("");

  const add = async () => {
    if (!text.trim()) return;
    try {
      await w.addFact({ text: text.trim(), kind, where: where.trim() || undefined, source: source.trim() || undefined });
      setText("");
      setWhere("");
      setSource("");
      setTab("kept");
      await reload();
      say("Fact kept.");
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not add the fact.", { bad: true });
    }
  };

  const list = (facts ?? []).filter((f) => f.status === tab);
  const count = (s: FactStatus) => (facts ?? []).filter((f) => f.status === s).length;

  return (
    <div className="wide" data-testid="facts-board">
      <h2 className="sec">Story facts</h2>
      <p className="lede2">
        Canon for every draft and critique. Decided facts are never contradicted; open-on-purpose questions are never
        answered. Only kept facts go into the prompts.
      </p>
      <div className="two" style={{ display: "grid", gridTemplateColumns: "minmax(0,1fr) 320px", gap: 28, alignItems: "start" }}>
        <div>
          <div className="tabs">
            <div role="tablist" aria-label="Fact status">
              {(["proposed", "kept", "skipped"] as FactStatus[]).map((s) => (
                <button key={s} role="tab" type="button" aria-selected={tab === s} onClick={() => setTab(s)}>
                  {s[0].toUpperCase() + s.slice(1)} · {count(s)}
                </button>
              ))}
            </div>
          </div>
          {tab === "kept" ? (
            KINDS.map((k) => {
              const xs = list.filter((f) => f.kind === k);
              if (!xs.length) return null;
              return (
                <div key={k} data-group={`kept-${k}`}>
                  <div className="fgroup">{KIND_LABEL[k]}</div>
                  <ul className="factlist wide">
                    {xs.map((f) => (
                      <FactRow key={f.id} f={f} onChanged={reload} wide />
                    ))}
                  </ul>
                </div>
              );
            })
          ) : (
            <ul className="factlist wide">
              {list.map((f) => (
                <FactRow key={f.id} f={f} onChanged={reload} wide />
              ))}
            </ul>
          )}
          {facts && !list.length && <p className="hint" style={{ marginTop: 14 }}>Nothing here.</p>}
        </div>
        <aside className="wr-margin">
          <section>
            <h4>Add a fact</h4>
            <textarea className="note" aria-label="New fact" placeholder="Mira is 34 in act one" value={text} onChange={(e) => setText(e.target.value)} />
            <div className="field-line" style={{ marginTop: 8 }}>
              <select className="sel" aria-label="New fact kind" value={kind} onChange={(e) => setKind(e.target.value as FactKind)}>
                {KINDS.map((k) => (
                  <option key={k} value={k}>
                    {KIND_LABEL[k]}
                  </option>
                ))}
              </select>
              <input type="text" aria-label="Where it applies" placeholder="where (scene 2)" value={where} onChange={(e) => setWhere(e.target.value)} />
              <input type="text" aria-label="Source" placeholder="source (optional)" value={source} onChange={(e) => setSource(e.target.value)} />
            </div>
            <Button onClick={add} disabled={!text.trim()}>
              Keep this fact
            </Button>
          </section>
        </aside>
      </div>
    </div>
  );
}
