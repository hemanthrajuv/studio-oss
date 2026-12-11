// SPDX-License-Identifier: AGPL-3.0-or-later
// Fountain screenplay parser, ported from prototype/web/text.js `fountain()`.
// It returns blocks (not HTML) and keeps every block's source line range (1-based, inclusive), so the
// script view can tag lines for critique notes, the compare view and the read-aloud highlight.

export type FxLine = { line: number; text: string };

export type FxBlock =
  | { kind: "scene"; scene: number; text: string; lineFrom: number; lineTo: number }
  | { kind: "transition"; text: string; lineFrom: number; lineTo: number }
  | { kind: "centered"; text: string; lineFrom: number; lineTo: number }
  | { kind: "action"; music: boolean; lines: FxLine[]; lineFrom: number; lineTo: number }
  | {
      kind: "dialogue";
      cue: string;
      parts: { kind: "paren" | "line"; line: number; text: string }[];
      lineFrom: number;
      lineTo: number;
    };

const HEADING = /^(INT|EXT|EST|INT\.?\/EXT|I\/E)[\s.]/i;
const TRANSITION = /^[A-Z0-9 .'\-]+(TO:|OUT\.|IN:)$/;

function isCue(line: string, next: string): boolean {
  if (!next) return false;
  if (line.startsWith("@")) return true;
  const bare = line.replace(/\(.*\)$/, "").trim();
  return (
    line === line.toUpperCase() &&
    /[A-Z]/.test(line) &&
    !/[.!?]$/.test(bare) &&
    line.length < 40 &&
    !line.startsWith("MUSIC:")
  );
}

export function parseFountain(src: string | null | undefined): FxBlock[] {
  const lines = (src ?? "").replace(/\r/g, "").split("\n");
  const out: FxBlock[] = [];
  let scene = 0;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    const n = i + 1;
    if (!line) continue;
    const prevBlank = i === 0 || !lines[i - 1].trim();
    const next = (lines[i + 1] ?? "").trim();
    if (prevBlank && (HEADING.test(line) || /^\.[A-Za-z]/.test(line))) {
      scene++;
      out.push({ kind: "scene", scene, text: line.replace(/^\./, "").toUpperCase(), lineFrom: n, lineTo: n });
      continue;
    }
    if (line.startsWith(">") && line.endsWith("<")) {
      out.push({ kind: "centered", text: line.slice(1, -1).trim(), lineFrom: n, lineTo: n });
      continue;
    }
    if (prevBlank && (TRANSITION.test(line) || line.startsWith(">"))) {
      out.push({ kind: "transition", text: line.replace(/^>\s*/, ""), lineFrom: n, lineTo: n });
      continue;
    }
    if (prevBlank && isCue(line, next)) {
      const parts: { kind: "paren" | "line"; line: number; text: string }[] = [];
      let j = i + 1;
      while (j < lines.length && lines[j].trim()) {
        const d = lines[j].trim();
        parts.push({ kind: d.startsWith("(") ? "paren" : "line", line: j + 1, text: d });
        j++;
      }
      out.push({ kind: "dialogue", cue: line.replace(/^@/, ""), parts, lineFrom: n, lineTo: j });
      i = j - 1;
      continue;
    }
    if (line.startsWith("#") || line.startsWith("=") || (line.startsWith("[[") && line.endsWith("]]"))) continue;
    // action: consecutive lines stay together
    const block: FxLine[] = [{ line: n, text: line }];
    while (i + 1 < lines.length && lines[i + 1].trim()) {
      i++;
      block.push({ line: i + 1, text: lines[i].trim() });
    }
    out.push({ kind: "action", music: /^MUSIC:/i.test(line), lines: block, lineFrom: n, lineTo: i + 1 });
  }
  return out;
}

/** Scene headings with their scene number and line, for the scene list and "listen from scene N". */
export function sceneList(src: string | null | undefined): { scene: number; text: string; line: number }[] {
  return parseFountain(src)
    .filter((b): b is Extract<FxBlock, { kind: "scene" }> => b.kind === "scene")
    .map((b) => ({ scene: b.scene, text: b.text, line: b.lineFrom }));
}

// Industry revision colours (WGA order), as the API assigns them: version n → REVISION_COLOURS[(n-1) % 9].
export const REVISION_COLOURS = [
  "white",
  "blue",
  "pink",
  "yellow",
  "green",
  "goldenrod",
  "buff",
  "salmon",
  "cherry",
] as const;
export type RevisionColour = (typeof REVISION_COLOURS)[number];

export function revisionColour(n: number): RevisionColour {
  return REVISION_COLOURS[(((n - 1) % 9) + 9) % 9];
}
