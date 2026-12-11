// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./learning.css";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api, ApiError } from "@/lib/api/client";
import { KIND_LABEL, secs, usd, type Span, type TraceDetail } from "@/lib/api/learning";

interface Row {
  span: Span;
  depth: number;
}

/** Parents before children, siblings in start order (the API sends spans by start time). */
function ordered(spans: Span[]): Row[] {
  const ids = new Set(spans.map((s) => s.id));
  const kids = new Map<string | null, Span[]>();
  for (const s of spans) {
    const p = s.parent_id && ids.has(s.parent_id) ? s.parent_id : null;
    kids.set(p, [...(kids.get(p) ?? []), s]);
  }
  const out: Row[] = [];
  const walk = (p: string | null, depth: number) => {
    for (const s of kids.get(p) ?? []) {
      out.push({ span: s, depth });
      walk(s.id, depth + 1);
    }
  };
  walk(null, 0);
  return out;
}

/** Screen 14, detail: the waterfall by span kind, flagged spans, the span panel and Copy as JSON. */
export function TracePage({ traceId, spanId }: { traceId: string; spanId?: string | null }) {
  const say = useToast();
  const [t, setT] = useState<TraceDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [sel, setSel] = useState<string | null>(spanId ?? null);

  useEffect(() => {
    api.get<TraceDetail>(`/traces/${encodeURIComponent(traceId)}`).then(
      (d) => {
        setT(d);
        // open the requested span, else the first flagged one, else the first
        setSel((cur) => cur ?? d.spans.find((s) => s.flag)?.id ?? d.spans[0]?.id ?? null);
      },
      (e) =>
        setErr(
          e instanceof ApiError && e.status === 403
            ? "Traces are for the production team."
            : e instanceof ApiError && e.status === 404
              ? "This trace does not exist or is not yours to see."
              : String(e.message ?? e),
        ),
    );
  }, [traceId]);

  const rows = useMemo(() => ordered(t?.spans ?? []), [t]);
  const scale = useMemo(() => {
    if (!t) return { t0: 0, total: 1 };
    const t0 = new Date(t.started_at).getTime();
    const ends = t.spans.map((s) => new Date(s.started_at).getTime() + (s.duration_ms ?? 0) - t0);
    return { t0, total: Math.max(1, t.duration_ms ?? 0, ...ends) };
  }, [t]);

  if (err)
    return (
      <WorkspaceShell>
        <div className="wide">
          <EmptyState action={<Link className="btn" href="/traces">All traces</Link>}>{err}</EmptyState>
        </div>
      </WorkspaceShell>
    );
  if (!t)
    return (
      <WorkspaceShell>
        <div className="wide">
          <p className="muted">Loading…</p>
        </div>
      </WorkspaceShell>
    );

  const span = t.spans.find((s) => s.id === sel) ?? null;
  const bar = (start: string, ms: number | null) => {
    const left = ((new Date(start).getTime() - scale.t0) / scale.total) * 100;
    const width = ((ms ?? 0) / scale.total) * 100;
    return { left: `${Math.max(0, Math.min(100, left))}%`, width: `${Math.max(0.3, Math.min(100, width))}%` };
  };

  const copy = async () => {
    if (!span) return;
    try {
      await navigator.clipboard.writeText(JSON.stringify(span, null, 2));
      say("Span copied as JSON.");
    } catch {
      say("Could not copy; your browser blocked the clipboard.", { bad: true });
    }
  };

  return (
    <WorkspaceShell>
      <div className="wide">
        <div className="ll-wfwrap">
          <div className="card pad" data-testid="trace-page">
            <div className="page-head">
              <span>
                <Link href="/traces">Traces</Link> / <b>{t.title}</b>
              </span>
              <span className="small muted" data-testid="trace-meta">
                {t.project_title ? `${t.project_title} · ` : ""}
                {t.kind} · {secs(t.duration_ms)} · {usd(t.cost_usd)} ·{" "}
                <Badge tone={t.status === "failed" ? "bad" : t.status === "succeeded" ? "stamp" : "neutral"}>{t.status}</Badge>
              </span>
            </div>
            <div className="ll-wf" role="list" aria-label="Spans" data-testid="waterfall">
              <button type="button" role="listitem" disabled style={{ cursor: "default" }}>
                <span className="nm">{t.title}</span>
                <span className="lane">
                  <i style={{ left: 0, width: "100%" }} />
                </span>
                <span className="d">{secs(t.duration_ms)}</span>
              </button>
              {rows.map(({ span: s, depth }) => (
                <button
                  key={s.id}
                  type="button"
                  role="listitem"
                  aria-current={s.id === sel ? "true" : undefined}
                  data-kind={s.kind}
                  data-flag={s.flag ? "true" : undefined}
                  onClick={() => setSel(s.id)}
                >
                  <span className="nm" style={{ paddingLeft: 18 + depth * 14 }}>
                    {s.flag && <span aria-label="flagged">⚑ </span>}
                    {s.name}
                  </span>
                  <span className="lane">
                    <i className={[s.kind, s.flag && "flagged"].filter(Boolean).join(" ")} style={bar(s.started_at, s.duration_ms)} />
                  </span>
                  <span className="d">{secs(s.duration_ms)}</span>
                </button>
              ))}
            </div>
            {t.more_spans > 0 && <p className="small muted">{t.more_spans} more spans not shown.</p>}
            <p className="small muted">Blue: LLM · gold: generation · green: AI judge · black: person. ⚑ marks where it went wrong.</p>
          </div>
          {span ? <SpanPanel traceId={t.id} span={span} onCopy={copy} /> : <div className="card pad muted">This trace has no spans.</div>}
        </div>
      </div>
    </WorkspaceShell>
  );
}

function SpanPanel({ traceId, span: s, onCopy }: { traceId: string; span: Span; onCopy: () => void }) {
  const [full, setFull] = useState<{ in?: string; out?: string }>({});
  useEffect(() => setFull({}), [s.id]);
  const load = async (part: "in" | "out") => {
    const r = await fetch(`/api/traces/${traceId}/spans/${s.id}/payload?part=${part}`, { credentials: "include" });
    setFull((f) => ({ ...f, [part]: r.ok ? undefined : "The full text could not be loaded." }));
    if (r.ok) {
      const body = await r.text();
      setFull((f) => ({ ...f, [part]: body }));
    }
  };
  const refs = Object.entries(s.refs ?? {});
  return (
    <aside className="card pad ll-spanbox" data-testid="span-panel">
      <h3 style={{ marginTop: 0 }}>
        {KIND_LABEL[s.kind] ?? s.kind} · {s.name}
      </h3>
      {(s.flag || s.error) && (
        <p className="ll-flagnote" data-testid="span-flag">
          {s.error || "Flagged: this step produced the output that was rejected"}
        </p>
      )}
      <dl>
        {s.model && (
          <>
            <dt>Model</dt>
            <dd>{s.model}</dd>
          </>
        )}
        {s.prompt_version_id && (
          <>
            <dt>Prompt</dt>
            <dd className="mono small" title={s.prompt_version_id}>
              version {s.prompt_version_id.slice(0, 8)}
            </dd>
          </>
        )}
        {(s.tokens_in != null || s.tokens_out != null) && (
          <>
            <dt>Tokens</dt>
            <dd>
              {(s.tokens_in ?? 0).toLocaleString()} in · {(s.tokens_out ?? 0).toLocaleString()} out
            </dd>
          </>
        )}
        <dt>Time</dt>
        <dd>{secs(s.duration_ms)}</dd>
        <dt>Cost</dt>
        <dd>{usd(s.cost_usd, 3)}</dd>
        {s.input_excerpt != null && (
          <>
            <dt>In</dt>
            <dd>
              <pre data-testid="span-in">{full.in ?? s.input_excerpt}</pre>
              {s.has_payload.in && full.in == null && (
                <button type="button" className="btn quiet small" onClick={() => load("in")}>
                  Show the full input
                </button>
              )}
            </dd>
          </>
        )}
        {s.output_excerpt != null && (
          <>
            <dt>Out</dt>
            <dd>
              <pre data-testid="span-out">{full.out ?? s.output_excerpt}</pre>
              {s.has_payload.out && full.out == null && (
                <button type="button" className="btn quiet small" onClick={() => load("out")}>
                  Show the full output
                </button>
              )}
            </dd>
          </>
        )}
        {refs.length > 0 && (
          <>
            <dt>Refs</dt>
            <dd>
              <pre data-testid="span-refs">{refs.map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`).join("\n")}</pre>
            </dd>
          </>
        )}
      </dl>
      <Button size="small" variant="quiet" onClick={onCopy}>
        Copy as JSON
      </Button>
    </aside>
  );
}
