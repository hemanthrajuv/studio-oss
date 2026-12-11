// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Start the film's writing once: from a loose idea, or from a finished script pasted in (it becomes
// script version 1, by you). An optional standing brief rides along in every writing prompt.

import { useState } from "react";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { useWriting } from "./WritingShell";

export function StartSheet() {
  const { w, reload } = useWriting();
  const say = useToast();
  const [entry, setEntry] = useState<"idea" | "script">("idea");
  const [text, setText] = useState("");
  const [brief, setBrief] = useState("");
  const [busy, setBusy] = useState(false);

  const start = async () => {
    if (!text.trim()) {
      say(entry === "idea" ? "Write the idea first." : "Paste the script first.", { bad: true });
      return;
    }
    setBusy(true);
    try {
      await w.start({ entry, text, brief: brief.trim() || undefined });
      await reload();
      say(entry === "idea" ? "Idea kept. Next: write the premise." : "Script saved as version 1. Next: draw the premise out of it.");
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not start.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="start" data-testid="start-sheet">
      <div className="page">
        <h2>Start the film</h2>
        <p className="lede">Begin from a loose idea, or paste a script you already have. You can change the brief at any time.</p>
        <div className="ways" role="group" aria-label="Start from">
          <button type="button" aria-pressed={entry === "idea"} onClick={() => setEntry("idea")}>
            <b>An idea</b>
            <small>A sentence or a page. The premise comes next.</small>
          </button>
          <button type="button" aria-pressed={entry === "script"} onClick={() => setEntry("script")}>
            <b>A script</b>
            <small>Paste a screenplay. It becomes version 1, and the premise is drawn out of it.</small>
          </button>
        </div>
        <label className="sr-only" htmlFor="start-text">
          {entry === "idea" ? "Idea" : "Script"}
        </label>
        <textarea
          id="start-text"
          className={entry === "script" ? "big script" : "big"}
          placeholder={entry === "idea" ? "A night guard counts the cars that never come back…" : "INT. KITCHEN - DAWN\n\n…"}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <h4 style={{ margin: "18px 0 6px" }}>Standing brief (optional)</h4>
        <p className="hint">Anything every draft must respect: setting, language, length, what to avoid.</p>
        <label className="sr-only" htmlFor="start-brief">
          Standing brief
        </label>
        <textarea
          id="start-brief"
          className="big"
          style={{ minHeight: 80 }}
          placeholder="Set in Bengaluru, English dialogue, no voiceover"
          value={brief}
          onChange={(e) => setBrief(e.target.value)}
        />
        <div className="row" style={{ marginTop: 18 }}>
          <Button variant="primary" onClick={start} busy={busy}>
            {entry === "idea" ? "Start from this idea" : "Start from this script"}
          </Button>
        </div>
      </div>
    </div>
  );
}

/** Standing brief editor for the margin. */
export function BriefEditor() {
  const { state, w, reload } = useWriting();
  const say = useToast();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState(state.brief ?? "");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      await w.setBrief(text);
      await reload();
      setOpen(false);
      say("Brief saved. The next run uses it.");
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not save the brief.", { bad: true });
    } finally {
      setBusy(false);
    }
  };
  return (
    <section>
      <h4>Standing brief</h4>
      {open ? (
        <>
          <textarea className="note" aria-label="Standing brief" value={text} onChange={(e) => setText(e.target.value)} />
          <div className="row">
            <Button size="small" onClick={save} busy={busy}>
              Save brief
            </Button>
            <Button size="small" variant="quiet" onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </div>
        </>
      ) : (
        <>
          <p className="hint" style={{ whiteSpace: "pre-wrap" }}>
            {state.brief || "No brief yet."}
          </p>
          <Button size="small" variant="quiet" onClick={() => (setText(state.brief ?? ""), setOpen(true))}>
            Edit brief
          </Button>
        </>
      )}
    </section>
  );
}
