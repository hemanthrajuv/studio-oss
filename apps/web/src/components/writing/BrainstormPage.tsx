// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Brainstorm (/p/[id]/brainstorm): logline index cards. Model suggestions are tinted yellow and say which
// model wrote them; people's cards are blue. Vote, keep, cut, edit, choose one; every card keeps its history.

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { useToast } from "@/components/Toast";
import type { Idea, IdeaEvent } from "@/lib/writing/api";
import { RunButton } from "./RunButton";
import { StartSheet } from "./StartSheet";
import { useWriting } from "./WritingShell";

const ACTION: Record<string, string> = {
  created: "wrote it",
  edited: "edited it",
  kept: "kept it",
  cut: "cut it",
  chosen: "chose it",
  unchosen: "unchose it",
  voted: "voted",
  unvoted: "took back a vote",
};

function author(i: Idea) {
  if (i.by_model) return i.model ? `Model · ${i.model}` : "Model";
  return i.by_user?.name ?? "Someone";
}

function IdeaCard({ idea, onChanged, onHistory }: { idea: Idea; onChanged: () => void; onHistory: () => void }) {
  const { w } = useWriting();
  const say = useToast();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(idea.text);

  const act = async (f: () => Promise<unknown>, done?: string) => {
    try {
      await f();
      onChanged();
      if (done) say(done);
    } catch (e) {
      say(e instanceof Error ? e.message : "That did not work.", { bad: true });
    }
  };

  const cls = ["icard", idea.by_model && "ai", idea.status === "cut" && "cut", idea.chosen && "chosen"].filter(Boolean).join(" ");
  return (
    <div className={cls} data-idea={idea.id} data-by={idea.by_model ? "model" : "person"} data-status={idea.status} data-chosen={idea.chosen || undefined}>
      {idea.chosen && <span className="chosen-mark">CHOSEN</span>}
      {editing ? (
        <>
          <textarea aria-label="Logline text" value={text} onChange={(e) => setText(e.target.value)} />
          <div className="row">
            <Button
              size="small"
              onClick={() =>
                act(async () => {
                  await w.patchIdea(idea.id, { text });
                  setEditing(false);
                })
              }
              disabled={!text.trim() || text === idea.text}
            >
              Save
            </Button>
            <Button size="small" variant="quiet" onClick={() => (setText(idea.text), setEditing(false))}>
              Cancel
            </Button>
          </div>
        </>
      ) : (
        <p>{idea.text}</p>
      )}
      <div className="by">
        <span>{author(idea)}</span>
        <button
          type="button"
          className="btn quiet small"
          style={{ padding: 0, color: idea.voted ? "var(--stamp)" : undefined }}
          aria-pressed={idea.voted}
          aria-label={idea.voted ? "Take back your vote" : "Vote for this logline"}
          onClick={() => act(() => w.vote(idea.id, !idea.voted))}
        >
          ▲ {idea.votes}
        </button>
      </div>
      <div className="tools">
        {!idea.chosen && idea.status !== "cut" && (
          <Button size="small" variant="quiet" onClick={() => act(() => w.choose(idea.id), "Chosen. The next premise uses this logline.")}>
            Choose
          </Button>
        )}
        {idea.status !== "kept" && (
          <Button size="small" variant="quiet" onClick={() => act(() => w.patchIdea(idea.id, { status: "kept" }))}>
            Keep
          </Button>
        )}
        {idea.status !== "cut" && !idea.chosen && (
          <Button size="small" variant="quiet" onClick={() => act(() => w.patchIdea(idea.id, { status: "cut" }))}>
            Cut
          </Button>
        )}
        {idea.status === "cut" && (
          <Button size="small" variant="quiet" onClick={() => act(() => w.patchIdea(idea.id, { status: "idea" }))}>
            Restore
          </Button>
        )}
        {!editing && (
          <Button size="small" variant="quiet" onClick={() => (setText(idea.text), setEditing(true))}>
            Edit
          </Button>
        )}
        <Button size="small" variant="quiet" onClick={onHistory}>
          History
        </Button>
      </div>
    </div>
  );
}

export function BrainstormPage() {
  const { state, w, reload } = useWriting();
  const say = useToast();
  const [ideas, setIdeas] = useState<Idea[] | null>(null);
  const [mine, setMine] = useState("");
  const [showCut, setShowCut] = useState(false);
  const [history, setHistory] = useState<{ idea: Idea; events: IdeaEvent[] } | null>(null);

  const load = useCallback(async () => {
    try {
      setIdeas(await w.ideas());
    } catch (e) {
      setIdeas([]);
      say(e instanceof Error ? e.message : "Could not load the cards.", { bad: true });
    }
  }, [w, say]);

  useEffect(() => {
    if (state.started) void load();
  }, [load, state.started]);

  if (!state.started) return <StartSheet />;

  const changed = async () => {
    await load();
    await reload();
  };

  const add = async () => {
    if (!mine.trim()) return;
    try {
      await w.addIdea(mine.trim());
      setMine("");
      await load();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not add the card.", { bad: true });
    }
  };

  const openHistory = async (idea: Idea) => {
    try {
      setHistory({ idea, events: await w.ideaHistory(idea.id) });
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load the history.", { bad: true });
    }
  };

  const visible = (ideas ?? []).filter((i) => showCut || i.status !== "cut");
  const cutCount = (ideas ?? []).filter((i) => i.status === "cut").length;
  // chosen first, then kept, then by votes, newest first
  visible.sort(
    (a, b) =>
      Number(b.chosen) - Number(a.chosen) ||
      Number(b.status === "kept") - Number(a.status === "kept") ||
      b.votes - a.votes ||
      b.created_at.localeCompare(a.created_at),
  );

  return (
    <div className="wide" data-testid="brainstorm">
      <h2 className="sec">Brainstorm</h2>
      <p className="lede2">
        Logline cards from you and the model (yellow). Vote, keep or cut, and choose one: the chosen logline goes into the
        next premise draft.
      </p>
      <div className="row" style={{ marginBottom: 22, alignItems: "flex-start" }}>
        <RunButton
          action="loglines"
          label="More loglines"
          variant="primary"
          run={(max) => w.generateIdeas(5, max)}
          onDone={(s) => {
            if (s === "succeeded") void load();
          }}
        />
        <div className="row" style={{ flex: 1, minWidth: 280 }}>
          <label className="sr-only" htmlFor="my-logline">
            Your logline
          </label>
          <input
            id="my-logline"
            type="text"
            className="linkin"
            placeholder="Add your own logline"
            value={mine}
            onChange={(e) => setMine(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && add()}
          />
          <Button onClick={add} disabled={!mine.trim()}>
            Add card
          </Button>
        </div>
      </div>
      {ideas && ideas.length === 0 && <p className="hint">No cards yet. Ask the model for some, or write your own.</p>}
      <div className="cards">
        {visible.map((i) => (
          <IdeaCard key={`${i.id}-${i.text}`} idea={i} onChanged={changed} onHistory={() => openHistory(i)} />
        ))}
      </div>
      {cutCount > 0 && (
        <Button variant="quiet" size="small" onClick={() => setShowCut((x) => !x)} style={{ marginTop: 16 }}>
          {showCut ? "Hide cut cards" : `Show ${cutCount} cut card${cutCount === 1 ? "" : "s"}`}
        </Button>
      )}
      {history && (
        <Dialog open onClose={() => setHistory(null)} title="Card history">
          <p style={{ fontFamily: "var(--prose)", fontSize: 17 }}>{history.idea.text}</p>
          <ul className="history" data-testid="idea-history">
            {history.events.map((e) => (
              <li key={e.id}>
                {e.action === "created" && history.idea.by_model ? (
                  // a model card's "created" event carries the person who ran the brainstorm
                  <>
                    <b>{history.idea.model ?? "The model"}</b> wrote it{e.by ? <>, asked by <b>{e.by.name}</b></> : null}
                  </>
                ) : (
                  <>
                    <b>{e.by?.name ?? "Someone"}</b> {ACTION[e.action] ?? e.action}
                  </>
                )}
                {e.action === "edited" && (
                  <>
                    : <del>{e.old_text}</del> → {e.new_text}
                  </>
                )}
                <br />
                <small>{new Date(e.at).toLocaleString()}</small>
              </li>
            ))}
          </ul>
          <div className="row" style={{ marginTop: 14 }}>
            <Button onClick={() => setHistory(null)}>Close</Button>
          </div>
        </Dialog>
      )}
    </div>
  );
}
