// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./board.css";
import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { Field } from "@/components/Field";
import { useToast } from "@/components/Toast";
import { api, ApiError } from "@/lib/api/client";
import type { GateCheck, Stage } from "@/lib/api/board";
import { gateLabel, pid, when } from "@/lib/projects";
import { isTeam, useSession } from "@/lib/session/SessionProvider";
import { roleLabel } from "@/lib/people";

/** Open boxes listed by a 409 from the pass route, if the body carries them. */
function openFrom(e: unknown): string[] | null {
  if (!(e instanceof ApiError) || e.status !== 409 || !e.body || typeof e.body !== "object") return null;
  const b = e.body as { open?: unknown; detail?: { open?: unknown } };
  const open = b.open ?? b.detail?.open;
  return Array.isArray(open) ? open.map(String) : null;
}

/**
 * A stage's gate: checklist ticks (with who and when), unmet requirements, Pass, Approve anyway with a
 * reason, the passes on record and Reopen. Used on the desk and by each stage's own page.
 */
/** Tick saves in flight, and a count that moves whenever one starts or ends. */
interface Writes {
  inflight: Set<Promise<void>>;
  seq: number;
}

export interface GateState {
  passed: boolean;
  needsLook: boolean;
  allTicked: boolean;
  unmet: string[];
  canPass: boolean;
  stage: Stage;
}

export interface GatePanelProps {
  projectId: string;
  /** The stage to show; or give stageKind and the panel finds the project's stage of that kind. */
  stage?: Stage;
  stageKind?: string;
  /** Called after a tick, pass or reopen changed the gate. */
  onChange?: () => void | Promise<void>;
  /** Reports the gate's state whenever it is (re)loaded or a box is ticked. */
  onState?: (s: GateState) => void;
  /** Change it to make the panel re-read the stage (e.g. after approving a version elsewhere). */
  refreshKey?: unknown;
}

/**
 * Shared gate panel. Stage pages embed it by kind:
 *   <GatePanel projectId={id} stageKind="premise" onChange={reload} onState={setGate} refreshKey={n} />
 * The desk passes the loaded stage directly.
 */
export function GatePanel({ projectId, stage, stageKind, onChange, onState, refreshKey }: GatePanelProps) {
  const [loaded, setLoaded] = useState<Stage | null>(null);
  const writes = useRef<Writes>({ inflight: new Set(), seq: 0 });
  const reads = useRef(0);
  const reload = useCallback(async () => {
    if (stage || !stageKind) return;
    const mine = ++reads.current;
    for (;;) {
      // Read only once the tick saves have settled, and read again if one started or finished meanwhile:
      // an answer that left the server before a save landed would undo that tick on screen.
      await Promise.allSettled([...writes.current.inflight]);
      const seq = writes.current.seq;
      const all = await api.get<Stage[]>(`/projects/${pid(projectId)}/stages`);
      if (mine !== reads.current) return; // a newer read is under way; its answer wins
      if (writes.current.seq !== seq) continue;
      setLoaded(all.find((s) => s.kind === stageKind) ?? null);
      return;
    }
  }, [projectId, stage, stageKind]);

  useEffect(() => {
    reload().catch(() => setLoaded(null));
  }, [reload, refreshKey]);

  const shown = stage ?? loaded;
  if (!shown || !shown.gate) return null;
  return (
    <GateBody
      key={shown.id}
      projectId={projectId}
      stage={shown}
      onState={onState}
      writes={writes.current}
      onChanged={async () => {
        await reload();
        await onChange?.();
      }}
    />
  );
}

function GateBody({
  projectId,
  stage,
  onChanged,
  onState,
  writes,
}: {
  projectId: string;
  stage: Stage;
  writes: Writes;
  onChanged: () => void | Promise<void>;
  onState?: (s: GateState) => void;
}) {
  const { me } = useSession();
  const team = isTeam(me);
  const say = useToast();
  const id = useId();
  const [checks, setChecks] = useState<GateCheck[]>(stage.checks);
  const [busy, setBusy] = useState(false);
  const [anyway, setAnyway] = useState<string[] | null>(null);
  const [reason, setReason] = useState("");
  const [reasonErr, setReasonErr] = useState<string | null>(null);
  const [reopening, setReopening] = useState(false);
  const base = `/projects/${pid(projectId)}/stages/${pid(stage.id)}`;

  useEffect(() => setChecks(stage.checks), [stage.checks]);
  useEffect(() => {
    onState?.({
      passed: stage.state === "passed" || stage.state === "needs_look",
      needsLook: stage.state === "needs_look",
      allTicked: checks.every((c) => c.checked),
      unmet: stage.unmet,
      canPass: stage.can_pass,
      stage,
    });
  }, [stage, checks, onState]);

  const label = gateLabel(stage.gate);
  const latest = stage.passes[0];
  const passed = stage.state === "passed" || stage.state === "needs_look";
  const open = checks.filter((c) => !c.checked).map((c) => c.label);
  const approver = stage.approver_name ?? (stage.approver_role ? roleLabel(stage.approver_role) : null);

  // Ticks show at once but save in the background; passing waits for them so the server sees every box,
  // and the panel's re-reads wait for them so a read sent before a save cannot undo the tick.
  const saving = writes.inflight;

  const tick = (c: GateCheck, checked: boolean) => {
    setChecks((xs) => xs.map((x) => (x.idx === c.idx ? { ...x, checked } : x)));
    const save = (async () => {
      try {
        const saved = await api.put<GateCheck>(`${base}/checks/${c.idx}`, { checked });
        setChecks((xs) => xs.map((x) => (x.idx === c.idx ? { ...x, ...saved, label: x.label } : x)));
      } catch (e) {
        setChecks((xs) => xs.map((x) => (x.idx === c.idx ? { ...x, checked: !checked } : x)));
        say(e instanceof Error ? e.message : "Could not save the tick.", { bad: true });
      }
    })();
    writes.seq++;
    saving.add(save);
    void save.finally(() => {
      saving.delete(save);
      writes.seq++;
    });
  };

  const pass = async (withReason?: string) => {
    setBusy(true);
    try {
      await Promise.all([...saving]);
      await api.post(`${base}/pass`, withReason ? { anyway: true, reason: withReason } : {});
      say(`${label} passed.`);
      setAnyway(null);
      await onChanged();
    } catch (e) {
      const o = openFrom(e);
      if (o && !withReason) openDialog("anyway", o);
      else say(e instanceof Error ? e.message : "Could not pass the gate.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const tryPass = () => {
    if (open.length) openDialog("anyway", open);
    else void pass();
  };

  const submitAnyway = (e: FormEvent) => {
    e.preventDefault();
    if (!reason.trim()) {
      setReasonErr("Say why it can pass with open boxes.");
      return;
    }
    void pass(reason.trim());
  };

  const submitReopen = async (e: FormEvent) => {
    e.preventDefault();
    if (!reason.trim()) {
      setReasonErr("Say why the gate reopens.");
      return;
    }
    setBusy(true);
    try {
      await api.post(`${base}/reopen`, { reason: reason.trim() });
      say(`${label} reopened.`);
      setReopening(false);
      await onChanged();
    } catch (err) {
      say(err instanceof Error ? err.message : "Could not reopen.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  function openDialog(kind: "anyway" | "reopen", list?: string[]) {
    setReason("");
    setReasonErr(null);
    if (kind === "anyway") setAnyway(list ?? open);
    else setReopening(true);
  }

  return (
    <section className="gate" data-testid="gate-panel" aria-label={`${label}: ${stage.name}`}>
      <h4>
        <span>
          {label} · {stage.name}
        </span>
        {stage.state === "needs_look" ? (
          <Badge tone="flag">Needs a look</Badge>
        ) : passed ? (
          <span className="stampmark">{latest?.anyway ? "Passed anyway" : "Passed"}</span>
        ) : (
          <Badge>Open</Badge>
        )}
      </h4>
      {team && approver && <p className="hint">Approver: {approver}</p>}

      {checks.length > 0 ? (
        <ul className="checks">
          {checks.map((c) => (
            <li key={c.idx}>
              <label>
                <input type="checkbox" checked={c.checked} onChange={(e) => tick(c, e.target.checked)} />
                <span>{c.label}</span>
                {c.checked && c.by_name && (
                  <small>
                    {c.by_name}
                    {c.at ? `, ${when(c.at)}` : ""}
                  </small>
                )}
              </label>
            </li>
          ))}
        </ul>
      ) : (
        <p className="hint">No checklist for this stage.</p>
      )}

      {stage.unmet.length > 0 && (
        <div className="unmet" role="note">
          Before this gate can pass:
          <ul>
            {stage.unmet.map((u) => (
              <li key={u}>{u}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="row">
        {(!passed || stage.state === "needs_look") && (
          <Button variant="stamp" onClick={tryPass} busy={busy} disabled={!stage.can_pass || stage.unmet.length > 0}>
            {stage.state === "needs_look" ? `Pass ${label} again` : `Pass ${label}`}
          </Button>
        )}
        {passed && stage.can_pass && (
          <Button variant="quiet" onClick={() => openDialog("reopen")}>
            Reopen
          </Button>
        )}
      </div>
      {!stage.can_pass && !passed && team && approver && <p className="hint">Only {approver} or an owner can pass this gate.</p>}

      {stage.passes.length > 0 && (
        <ul className="passes" aria-label="Passes on record">
          {stage.passes.map((p) => (
            <li key={p.id}>
              Passed by {p.passed_by_name ?? "someone"}, {when(p.passed_at)}
              {p.anyway && (
                <>
                  {" "}
                  — anyway ({p.open_checks.length} open): “{p.reason}”
                </>
              )}
              {p.reopened_at && (
                <>
                  <br />
                  Reopened by {p.reopened_by_name ?? "someone"}, {when(p.reopened_at)}: “{p.reopen_reason}”
                </>
              )}
            </li>
          ))}
        </ul>
      )}

      <Dialog open={anyway !== null} onClose={() => setAnyway(null)} title="Approve anyway">
        <form onSubmit={submitAnyway} noValidate>
          <p>These boxes are still open:</p>
          <ul>
            {(anyway ?? []).map((o) => (
              <li key={o}>{o}</li>
            ))}
          </ul>
          <Field label="Reason" htmlFor={`${id}-anyway`} error={reasonErr}>
            <textarea id={`${id}-anyway`} value={reason} onChange={(e) => setReason(e.target.value)} autoFocus />
          </Field>
          <div className="dialog-actions">
            <Button variant="quiet" onClick={() => setAnyway(null)}>
              Cancel
            </Button>
            <Button type="submit" variant="stamp" busy={busy}>
              Approve anyway
            </Button>
          </div>
        </form>
      </Dialog>

      <Dialog open={reopening} onClose={() => setReopening(false)} title={`Reopen ${label}`}>
        <form onSubmit={submitReopen} noValidate>
          <p className="hint">Later stages close to new work until this gate passes again. Nothing made in them is deleted.</p>
          <Field label="Reason" htmlFor={`${id}-reopen`} error={reasonErr}>
            <textarea id={`${id}-reopen`} value={reason} onChange={(e) => setReason(e.target.value)} autoFocus />
          </Field>
          <div className="dialog-actions">
            <Button variant="quiet" onClick={() => setReopening(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="danger" busy={busy}>
              Reopen
            </Button>
          </div>
        </form>
      </Dialog>
    </section>
  );
}
