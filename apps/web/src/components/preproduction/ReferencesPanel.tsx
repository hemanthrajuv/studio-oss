// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// References of one asset on its card page: research findings to keep or skip (pictures and facts),
// pictures added by hand, links research refused, "research again" with a steer (earlier decisions
// stay), and Gate D: what still waits for review and which assets have no kept picture.

import "./prepro.css";
import { useCallback, useEffect, useMemo, useState, type ChangeEvent } from "react";
import { Button } from "@/components/Button";
import { GatePanel } from "@/components/board/GatePanel";
import { MediaImg } from "@/components/generation/MediaImg";
import { useToast } from "@/components/Toast";
import { preproApi, referencesApi, type GateD, type Reference, type ResearchRun } from "@/lib/preproduction/api";
import { writingApi, type Fact } from "@/lib/writing/api";
import { QuotedRun } from "./QuotedRun";

const msg = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);
const ORDER: Record<string, number> = { proposed: 0, kept: 1, skipped: 2 };

export function ReferencesPanel({ projectId, assetId, assetName, canEdit, refreshKey }: { projectId: string; assetId: string; assetName: string; canEdit: boolean; refreshKey?: unknown }) {
  const refs = useMemo(() => referencesApi(projectId), [projectId]);
  const w = useMemo(() => writingApi(projectId), [projectId]);
  const say = useToast();
  const [pics, setPics] = useState<Reference[] | null>(null);
  const [facts, setFacts] = useState<Fact[]>([]);
  const [runs, setRuns] = useState<ResearchRun[]>([]);
  const [gate, setGate] = useState<GateD | null>(null);
  const [gateKey, setGateKey] = useState(0);
  const [steer, setSteer] = useState("");
  const [showSkipped, setShowSkipped] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [p, r, g, f] = await Promise.all([refs.list({ assetId }), refs.runs(assetId), refs.gate(), w.facts().catch(() => [] as Fact[])]);
      setPics(p);
      setRuns(r);
      setGate(g);
      const runIds = new Set(r.map((x) => x.id));
      setFacts(f.filter((x) => x.origin_type === "research" && x.origin_id && runIds.has(x.origin_id)));
      setGateKey((k) => k + 1);
    } catch (e) {
      say(msg(e, "Could not load the references."), { bad: true });
      setPics([]);
    }
  }, [refs, w, assetId, say]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const running = runs.some((r) => r.state === "queued" || r.state === "running");
  useEffect(() => {
    if (!running) return;
    const t = setInterval(load, 2500);
    return () => clearInterval(t);
  }, [running, load]);

  const decide = async (r: Reference, status: "kept" | "skipped" | "proposed") => {
    setBusy(r.id);
    try {
      await refs.patch(r.id, { status });
      await load();
    } catch (e) {
      say(msg(e, "Could not change it."), { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const decideFact = async (f: Fact, status: "kept" | "skipped") => {
    setBusy(f.id);
    try {
      await w.patchFact(f.id, { status });
      await load();
    } catch (e) {
      say(msg(e, "Could not change it."), { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const upload = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setBusy("upload");
    try {
      const m = await preproApi(projectId).upload(file);
      await refs.add({ origin: "upload", media_id: m.id, asset_id: assetId, title: file.name.replace(/\.[^.]+$/, "") });
      say(`Added a picture to ${assetName}.`);
      await load();
    } catch (err) {
      say(msg(err, "Could not add the picture."), { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const list = (pics ?? []).slice().sort((a, b) => ORDER[a.status] - ORDER[b.status]);
  const shown = list.filter((r) => showSkipped || r.status !== "skipped");
  const skipped = list.filter((r) => r.status === "skipped").length;
  const waiting = list.filter((r) => r.status === "proposed").length + facts.filter((f) => f.status === "proposed").length;
  const last = runs[0];

  return (
    <section className="refs" data-testid="references-panel" aria-label="References">
      <h4>References</h4>
      <p className="hint">
        {waiting ? `${waiting} finding${waiting === 1 ? "" : "s"} to review.` : "Nothing waiting."} Web pictures are for reference only.
      </p>

      {last && (
        <p className="hint" data-testid="research-state">
          Research {last.state === "done" ? `found ${last.proposed} picture${last.proposed === 1 ? "" : "s"}` : last.state}
          {last.steer ? ` (steer: ${last.steer})` : ""}
          {last.error ? `: ${last.error}` : ""}
        </p>
      )}

      <div className="pics refs-grid">
        {shown.map((r) => (
          <figure key={r.id} className="pic" data-ref={r.title} data-status={r.status} style={{ margin: 0 }}>
            <div className="img">
              <MediaImg id={r.media_id} alt={r.title || "reference"} />
            </div>
            <figcaption className="body">
              <b>{r.title || "Untitled"}</b>
              {r.take && <div className="hint">{r.take}</div>}
              {r.source_page_url && (
                <div className="hint">
                  <a href={r.source_page_url} target="_blank" rel="noreferrer noopener">
                    source
                  </a>
                </div>
              )}
              <div className="verdict" data-verdict={r.status === "kept" ? "pass" : r.status === "skipped" ? "fail" : "pending"} data-testid="ref-status">
                {r.status}
              </div>
              {canEdit && (
                <div style={{ display: "flex", gap: 4, marginTop: 4 }}>
                  {r.status !== "kept" && (
                    <Button size="small" onClick={() => decide(r, "kept")} busy={busy === r.id} aria-label={`Keep ${r.title}`}>
                      Keep
                    </Button>
                  )}
                  {r.status !== "skipped" && (
                    <Button size="small" variant="quiet" onClick={() => decide(r, "skipped")} busy={busy === r.id} aria-label={`Skip ${r.title}`}>
                      Skip
                    </Button>
                  )}
                </div>
              )}
            </figcaption>
          </figure>
        ))}
      </div>
      {pics && !list.length && <p className="hint">No pictures yet.</p>}
      {skipped > 0 && (
        <Button size="small" variant="quiet" onClick={() => setShowSkipped(!showSkipped)}>
          {showSkipped ? "Hide skipped" : `Show ${skipped} skipped`}
        </Button>
      )}

      {facts.length > 0 && (
        <>
          <h4 style={{ marginTop: 12 }}>Facts found</h4>
          <ul className="vlist" aria-label="Research facts">
            {facts.map((f) => (
              <li key={f.id} data-status={f.status}>
                {f.text}
                {f.source && (
                  <>
                    {" "}
                    <a className="hint" href={f.source} target="_blank" rel="noreferrer noopener">
                      source
                    </a>
                  </>
                )}
                <span className="hint"> · {f.status}</span>
                {canEdit && f.status === "proposed" && (
                  <span style={{ display: "inline-flex", gap: 4, marginLeft: 6 }}>
                    <Button size="small" onClick={() => decideFact(f, "kept")} busy={busy === f.id}>
                      Keep
                    </Button>
                    <Button size="small" variant="quiet" onClick={() => decideFact(f, "skipped")} busy={busy === f.id}>
                      Skip
                    </Button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        </>
      )}

      {last && last.refused.length > 0 && (
        <details style={{ marginTop: 8 }}>
          <summary className="hint">{last.refused.length} link{last.refused.length === 1 ? "" : "s"} refused</summary>
          <ul className="vlist" aria-label="Refused links">
            {last.refused.map((x, i) => (
              <li key={i} className="hint">
                {String(x.url ?? "")}: {String(x.message ?? x.reason ?? "")}
              </li>
            ))}
          </ul>
        </details>
      )}

      {canEdit && (
        <div style={{ marginTop: 12 }}>
          <label className="btn small" aria-busy={busy === "upload" || undefined}>
            Add a picture
            <input type="file" accept="image/*" className="sr-only" aria-label={`Picture for ${assetName}`} onChange={upload} />
          </label>
          <div className="field" style={{ marginTop: 10 }}>
            <label htmlFor="steer">Research again, with a steer</label>
            <input id="steer" className="input" value={steer} onChange={(e) => setSteer(e.target.value)} placeholder="e.g. 1950s Welsh pit villages" />
          </div>
          <QuotedRun
            label="Research again"
            quote={() => refs.estimate(assetId, steer)}
            run={async () => (await refs.research(assetId, steer)).job}
            onDone={() => void load()}
            disabled={running}
            quoteKey={steer}
          />
        </div>
      )}

      <div data-testid="gate-d" style={{ marginTop: 16 }}>
        {gate && gate.to_review > 0 && (
          <p className="hint">
            {gate.pictures_to_review} picture{gate.pictures_to_review === 1 ? "" : "s"} and {gate.facts_to_review} fact{gate.facts_to_review === 1 ? "" : "s"} wait across the project.
          </p>
        )}
        <GatePanel projectId={projectId} stageKind="references" refreshKey={gateKey} />
      </div>
    </section>
  );
}
