// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Notes pinned to one version. Open notes drive the next revision; the revision marks them done.

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import type { Note } from "@/lib/writing/api";
import { shortDate } from "./VersionStack";
import { useWriting } from "./WritingShell";

export function NotesMargin({ versionId, refreshKey, onChange }: { versionId: string; refreshKey?: unknown; onChange?: () => void }) {
  const { w } = useWriting();
  const say = useToast();
  const [notes, setNotes] = useState<Note[] | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setNotes(await w.notes(versionId));
    } catch {
      setNotes([]);
    }
  }, [w, versionId]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const add = async () => {
    if (!text.trim()) return;
    setBusy(true);
    try {
      await w.addNote(versionId, text.trim());
      setText("");
      await load();
      onChange?.();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not pin the note.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const done = async (n: Note) => {
    try {
      await w.noteDone(n.id);
      await load();
      onChange?.();
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not mark it done.", { bad: true });
    }
  };

  const open = notes?.filter((n) => !n.done_by_version_id) ?? [];
  const closed = notes?.filter((n) => n.done_by_version_id) ?? [];

  return (
    <section data-testid="notes">
      <h4>Notes on this version</h4>
      <p className="hint">The next revision answers every open note and marks it done.</p>
      <ul className="notes">
        {open.map((n) => (
          <li key={n.id}>
            {n.text}
            <small>
              {n.by?.name ?? "someone"} · {shortDate(n.at)} ·{" "}
              <button type="button" className="btn quiet small" style={{ padding: 0 }} onClick={() => done(n)}>
                mark done
              </button>
            </small>
          </li>
        ))}
        {closed.map((n) => (
          <li key={n.id} className="done">
            {n.text}
            <small>done{n.done_by_n ? ` by version ${n.done_by_n}` : ""}</small>
          </li>
        ))}
      </ul>
      <label className="sr-only" htmlFor={`note-${versionId}`}>
        New note
      </label>
      <textarea
        id={`note-${versionId}`}
        className="note"
        placeholder="What should the next version change?"
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <div className="row" style={{ marginTop: 6 }}>
        <Button size="small" onClick={add} busy={busy} disabled={!text.trim()}>
          Pin note
        </Button>
      </div>
    </section>
  );
}
