// SPDX-License-Identifier: AGPL-3.0-or-later
// Small Markdown parser for premise pages and critiques, ported from prototype/web/text.js `markdown()`.
// It returns blocks with source line ranges (1-based, inclusive) and inline tokens, never HTML, so React
// renders it without dangerouslySetInnerHTML and the read-aloud highlight can map paragraphs by line.

export type Inline = { t: "text" | "b" | "i" | "code"; s: string };

export type MdItem = { line: number; lineTo: number; text: Inline[] };

export type MdBlock =
  | { kind: "heading"; level: number; text: Inline[]; lineFrom: number; lineTo: number }
  | { kind: "para"; text: Inline[]; lineFrom: number; lineTo: number }
  | { kind: "list"; ordered: boolean; items: MdItem[]; lineFrom: number; lineTo: number }
  | { kind: "quote"; text: Inline[]; lineFrom: number; lineTo: number }
  | { kind: "table"; head: Inline[][]; rows: { line: number; cells: Inline[][] }[]; lineFrom: number; lineTo: number }
  | { kind: "code"; text: string; lineFrom: number; lineTo: number }
  | { kind: "hr"; lineFrom: number; lineTo: number };

const INLINE = /(`[^`]+`)|(\*\*[^*]+\*\*)|((?:^|(?<=[\s(]))\*[^*\s][^*]*\*)|((?:^|(?<=[\s(]))_[^_\s][^_]*_)/g;

export function inline(s: string): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  for (const m of s.matchAll(INLINE)) {
    const at = m.index ?? 0;
    if (at > last) out.push({ t: "text", s: s.slice(last, at) });
    const tok = m[0];
    if (m[1]) out.push({ t: "code", s: tok.slice(1, -1) });
    else if (m[2]) out.push({ t: "b", s: tok.slice(2, -2) });
    else out.push({ t: "i", s: tok.slice(1, -1) });
    last = at + tok.length;
  }
  if (last < s.length) out.push({ t: "text", s: s.slice(last) });
  return out;
}

export function plain(tokens: Inline[]): string {
  return tokens.map((t) => t.s).join("");
}

const ROW = /^\s*\|.*\|\s*$/;
const RULE = /^\s*\|[\s:|-]+\|\s*$/;
const ITEM = /^(\s*)([-*]|\d+[.)])\s+(.*)/;

export function parseMarkdown(src: string | null | undefined): MdBlock[] {
  const lines = (src ?? "").replace(/\r/g, "").split("\n");
  const out: MdBlock[] = [];
  let i = 0;
  let para: string[] = [];
  let paraFrom = 0;
  const flush = () => {
    if (para.length) out.push({ kind: "para", text: inline(para.join(" ")), lineFrom: paraFrom, lineTo: paraFrom + para.length - 1 });
    para = [];
  };
  while (i < lines.length) {
    const line = lines[i];
    const n = i + 1;
    if (/^```/.test(line)) {
      flush();
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) body.push(lines[i++]);
      out.push({ kind: "code", text: body.join("\n"), lineFrom: n, lineTo: Math.min(i + 1, lines.length) });
      i++;
      continue;
    }
    const h = line.match(/^(#{1,4})\s+(.*)/);
    if (h) {
      flush();
      out.push({ kind: "heading", level: Math.min(h[1].length + 1, 5), text: inline(h[2]), lineFrom: n, lineTo: n });
      i++;
      continue;
    }
    if (ROW.test(line) && RULE.test(lines[i + 1] ?? "")) {
      flush();
      const cells = (l: string) =>
        l.trim().replace(/^\||\|$/g, "").split("|").map((c) => inline(c.trim()));
      const head = cells(line);
      i += 2;
      const rows: { line: number; cells: Inline[][] }[] = [];
      while (i < lines.length && ROW.test(lines[i])) {
        rows.push({ line: i + 1, cells: cells(lines[i]) });
        i++;
      }
      out.push({ kind: "table", head, rows, lineFrom: n, lineTo: i });
      continue;
    }
    if (ITEM.test(line)) {
      flush();
      const first = line.match(ITEM)!;
      const ordered = /\d/.test(first[2]);
      const items: { line: number; lineTo: number; raw: string }[] = [];
      while (i < lines.length) {
        const m = lines[i].match(ITEM);
        if (m) {
          items.push({ line: i + 1, lineTo: i + 1, raw: m[3] });
          i++;
          continue;
        }
        if (lines[i].trim() && /^\s{2,}/.test(lines[i]) && items.length) {
          const last = items[items.length - 1];
          last.raw += " " + lines[i].trim();
          last.lineTo = i + 1;
          i++;
          continue;
        }
        break;
      }
      out.push({
        kind: "list",
        ordered,
        items: items.map((it) => ({
          line: it.line,
          lineTo: it.lineTo,
          text: inline(it.raw.replace(/^\[( |x)\]\s*/, (_m, x) => (x === "x" ? "☑ " : "☐ "))),
        })),
        lineFrom: n,
        lineTo: i,
      });
      continue;
    }
    if (/^>\s?/.test(line)) {
      flush();
      const q: string[] = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) q.push(lines[i++].replace(/^>\s?/, ""));
      out.push({ kind: "quote", text: inline(q.join(" ")), lineFrom: n, lineTo: i });
      continue;
    }
    if (/^(-{3,}|\*{3,})\s*$/.test(line)) {
      flush();
      out.push({ kind: "hr", lineFrom: n, lineTo: n });
      i++;
      continue;
    }
    if (!line.trim()) {
      flush();
      i++;
      continue;
    }
    if (!para.length) paraFrom = n;
    para.push(line.trim());
    i++;
  }
  flush();
  return out;
}
