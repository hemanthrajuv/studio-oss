// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Compare two script versions: the API's line diff shown side by side (removed from A, added in B),
// in screenplay order. Unchanged runs longer than a few lines fold away.

import { useEffect, useState } from "react";
import type { DiffLine } from "@/lib/writing/api";
import { useWriting } from "./WritingShell";

type Row = { a: DiffLine | null; b: DiffLine | null };

const OPS: Record<string, DiffLine["op"]> = { equal: "equal", " ": "equal", same: "equal", add: "add", "+": "add", insert: "add", added: "add", remove: "remove", "-": "remove", delete: "remove", removed: "remove" };

export function normaliseDiff(raw: unknown): DiffLine[] {
  const list = Array.isArray(raw) ? raw : raw && typeof raw === "object" && Array.isArray((raw as { lines?: unknown }).lines) ? (raw as { lines: unknown[] }).lines : [];
  return list.map((x) => {
    const r = x as Record<string, unknown>;
    return {
      op: OPS[String(r.op ?? r.kind ?? r.tag ?? "equal")] ?? "equal",
      text: String(r.text ?? r.line ?? ""),
      a: (r.a ?? r.a_line ?? r.old_line ?? null) as number | null,
      b: (r.b ?? r.b_line ?? r.new_line ?? null) as number | null,
    };
  });
}

/** Pair each run of removed lines with the run of added lines that follows it. */
export function toRows(lines: DiffLine[]): Row[] {
  const rows: Row[] = [];
  let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (l.op === "equal") {
      rows.push({ a: l, b: l });
      i++;
      continue;
    }
    const rem: DiffLine[] = [];
    const add: DiffLine[] = [];
    while (i < lines.length && lines[i].op !== "equal") {
      (lines[i].op === "remove" ? rem : add).push(lines[i]);
      i++;
    }
    for (let k = 0; k < Math.max(rem.length, add.length); k++) rows.push({ a: rem[k] ?? null, b: add[k] ?? null });
  }
  return rows;
}

export function DiffView({ a, b, aLabel, bLabel }: { a: string; b: string; aLabel: string; bLabel: string }) {
  const { w } = useWriting();
  const [lines, setLines] = useState<DiffLine[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);

  useEffect(() => {
    setLines(null);
    w.diff(a, b)
      .then((d) => setLines(normaliseDiff(d)))
      .catch((e) => setErr(e instanceof Error ? e.message : "Could not compare."));
  }, [w, a, b]);

  if (err) return <p className="err">{err}</p>;
  if (!lines) return <p className="muted">Comparing…</p>;
  const rows = toRows(lines);
  const changed = rows.filter((r) => r.a?.op !== "equal" || r.b?.op !== "equal").length;
  const keep = new Set<number>();
  rows.forEach((r, i) => {
    if (r.a?.op === "equal" && r.b?.op === "equal") return;
    for (let k = i - 2; k <= i + 2; k++) keep.add(k);
  });

  const out: React.ReactNode[] = [];
  let folded = 0;
  rows.forEach((r, i) => {
    const same = r.a?.op === "equal" && r.b?.op === "equal";
    if (same && !showAll && !keep.has(i)) {
      folded++;
      return;
    }
    if (folded) {
      out.push(
        <div key={`f${i}`} className="diff-fold">
          <button type="button" className="btn quiet small" onClick={() => setShowAll(true)}>
            {folded} unchanged line{folded === 1 ? "" : "s"}
          </button>
        </div>,
      );
      folded = 0;
    }
    out.push(
      <div key={i} className="side-row">
        <div className={`diff-row ${same ? "" : r.a ? "remove" : "blank"}`} data-op={same ? "equal" : r.a ? "remove" : undefined}>
          <span className="n">{r.a?.a ?? ""}</span>
          <span className="t">{r.a?.text ?? ""}</span>
        </div>
        <div className={`diff-row ${same ? "" : r.b ? "add" : "blank"}`} data-op={same ? "equal" : r.b ? "add" : undefined}>
          <span className="n">{r.b?.b ?? ""}</span>
          <span className="t">{r.b?.text ?? ""}</span>
        </div>
      </div>,
    );
  });
  if (folded)
    out.push(
      <div key="fend" className="diff-fold">
        <button type="button" className="btn quiet small" onClick={() => setShowAll(true)}>
          {folded} unchanged line{folded === 1 ? "" : "s"}
        </button>
      </div>,
    );

  return (
    <div className="diff" data-testid="diff">
      <div className="side-row side-head">
        <b>{aLabel}</b>
        <b>{bLabel}</b>
      </div>
      <p className="hint">{changed ? `${changed} changed line${changed === 1 ? "" : "s"}.` : "No differences."}</p>
      {out}
    </div>
  );
}
