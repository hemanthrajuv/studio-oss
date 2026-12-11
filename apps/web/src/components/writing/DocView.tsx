// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Document views for writing: Screenplay (Fountain) and Prose (Markdown). Both render from parsed blocks
// (no HTML strings). Read units carry data-lf / data-lt (source lines, for the read-aloud highlight) and
// every source line gets an id `${idPrefix}L${n}` so critique notes and compare views can point at it.

import { Fragment, forwardRef, type ReactNode } from "react";
import { parseFountain } from "@/lib/writing/fountain";
import { parseMarkdown, type Inline } from "@/lib/writing/markdown";

export interface LineMark {
  /** marker label shown in the gutter (e.g. note number) */
  label: string;
  title?: string;
  onClick?: () => void;
}

interface ViewProps {
  body: string;
  idPrefix?: string;
  /** source line → marks shown beside it */
  marks?: Record<number, LineMark[]>;
  /** lines to tint (e.g. the line a clicked note is about) */
  focus?: { from: number; to: number } | null;
  /** render a Listen-from-here control on scene headings / headings */
  onListenFrom?: (line: number) => void;
}

function Inl({ t }: { t: Inline[] }) {
  return (
    <>
      {t.map((x, i) =>
        x.t === "b" ? (
          <strong key={i}>{x.s}</strong>
        ) : x.t === "i" ? (
          <em key={i}>{x.s}</em>
        ) : x.t === "code" ? (
          <code key={i}>{x.s}</code>
        ) : (
          <Fragment key={i}>{x.s}</Fragment>
        ),
      )}
    </>
  );
}

function Marks({ marks }: { marks?: LineMark[] }) {
  if (!marks?.length) return null;
  return (
    <span className="line-marks">
      {marks.map((m, i) => (
        <button key={i} type="button" className="line-mark" title={m.title} onClick={m.onClick} aria-label={m.title ?? `Note ${m.label}`}>
          {m.label}
        </button>
      ))}
    </span>
  );
}

function lineProps(n: number, p: ViewProps) {
  const inFocus = p.focus && n >= p.focus.from && n <= p.focus.to;
  return { id: `${p.idPrefix ?? ""}L${n}`, "data-line": n, className: inFocus ? "ln focus" : "ln" };
}

function ListenHere({ line, on }: { line: number; on?: (line: number) => void }) {
  if (!on) return null;
  return (
    <button type="button" className="listen-here" onClick={() => on(line)} aria-label="Listen from here" title="Listen from here">
      ▶
    </button>
  );
}

export const Screenplay = forwardRef<HTMLDivElement, ViewProps>(function Screenplay(props, ref) {
  const blocks = parseFountain(props.body);
  const m = props.marks ?? {};
  const L = (n: number, children: ReactNode) => (
    <span {...lineProps(n, props)}>
      {children}
      <Marks marks={m[n]} />
    </span>
  );
  return (
    <div className="screenplay" ref={ref} data-testid="screenplay">
      {blocks.map((b) => {
        const unit = { "data-lf": b.lineFrom, "data-lt": b.lineTo };
        switch (b.kind) {
          case "scene":
            return (
              <div key={b.lineFrom} className="fx-scene" data-scene={b.scene} {...unit}>
                <span className="fx-num">{b.scene}</span>
                {L(b.lineFrom, b.text)}
                <span className="fx-num">{b.scene}</span>
                <ListenHere line={b.lineFrom} on={props.onListenFrom} />
              </div>
            );
          case "transition":
            return (
              <div key={b.lineFrom} className="fx-transition" {...unit}>
                {L(b.lineFrom, b.text)}
              </div>
            );
          case "centered":
            return (
              <div key={b.lineFrom} className="fx-centered" {...unit}>
                {L(b.lineFrom, b.text)}
              </div>
            );
          case "action":
            return (
              <div key={b.lineFrom} className={b.music ? "fx-action fx-music" : "fx-action"} {...unit}>
                {b.lines.map((l, i) => (
                  <Fragment key={l.line}>
                    {i > 0 && <br />}
                    {L(l.line, l.text)}
                  </Fragment>
                ))}
              </div>
            );
          case "dialogue":
            return (
              <div key={b.lineFrom} className="fx-speech" {...unit}>
                <div className="fx-cue">{L(b.lineFrom, b.cue)}</div>
                {b.parts.map((d) => (
                  <div key={d.line} className={d.kind === "paren" ? "fx-paren" : "fx-dialogue"}>
                    {L(d.line, d.text)}
                  </div>
                ))}
              </div>
            );
        }
      })}
    </div>
  );
});

export const Prose = forwardRef<HTMLDivElement, ViewProps>(function Prose(props, ref) {
  const blocks = parseMarkdown(props.body);
  const m = props.marks ?? {};
  const unit = (a: number, b: number) => ({ "data-lf": a, "data-lt": b });
  const lp = (n: number) => lineProps(n, props);
  return (
    <div className="prose" ref={ref} data-testid="prose">
      {blocks.map((b) => {
        const k = b.lineFrom;
        switch (b.kind) {
          case "heading": {
            const H = `h${b.level}` as "h2" | "h3" | "h4" | "h5";
            return (
              <H key={k} {...unit(b.lineFrom, b.lineTo)} {...lp(b.lineFrom)}>
                <Inl t={b.text} />
                <Marks marks={m[b.lineFrom]} />
                <ListenHere line={b.lineFrom} on={props.onListenFrom} />
              </H>
            );
          }
          case "para":
            return (
              <p key={k} {...unit(b.lineFrom, b.lineTo)} {...lp(b.lineFrom)}>
                <Inl t={b.text} />
                <Marks marks={collect(m, b.lineFrom, b.lineTo)} />
              </p>
            );
          case "quote":
            return (
              <blockquote key={k} {...unit(b.lineFrom, b.lineTo)} {...lp(b.lineFrom)}>
                <Inl t={b.text} />
                <Marks marks={collect(m, b.lineFrom, b.lineTo)} />
              </blockquote>
            );
          case "list": {
            const T = b.ordered ? "ol" : "ul";
            return (
              <T key={k}>
                {b.items.map((it) => (
                  <li key={it.line} {...unit(it.line, it.lineTo)} {...lp(it.line)}>
                    <Inl t={it.text} />
                    <Marks marks={collect(m, it.line, it.lineTo)} />
                  </li>
                ))}
              </T>
            );
          }
          case "table":
            return (
              <div key={k} className="table">
                <table>
                  <thead>
                    <tr {...unit(b.lineFrom, b.lineFrom)}>
                      {b.head.map((c, i) => (
                        <th key={i}>
                          <Inl t={c} />
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {b.rows.map((r) => (
                      <tr key={r.line} {...unit(r.line, r.line)} {...lp(r.line)}>
                        {r.cells.map((c, i) => (
                          <td key={i}>
                            <Inl t={c} />
                            {i === r.cells.length - 1 && <Marks marks={m[r.line]} />}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          case "code":
            return (
              <pre key={k} className="code" {...unit(b.lineFrom, b.lineTo)}>
                {b.text}
              </pre>
            );
          case "hr":
            return <hr key={k} />;
        }
      })}
    </div>
  );
});

function collect(m: Record<number, LineMark[]>, a: number, b: number): LineMark[] {
  const out: LineMark[] = [];
  for (let n = a; n <= b; n++) if (m[n]) out.push(...m[n]);
  return out;
}

/** Scroll a source line into view and flash it. */
export function scrollToLine(idPrefix: string, line: number) {
  const el = document.getElementById(`${idPrefix}L${line}`);
  if (!el) return false;
  el.scrollIntoView({ block: "center", behavior: "smooth" });
  el.classList.remove("flash");
  void el.offsetWidth;
  el.classList.add("flash");
  return true;
}
