// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "./review.css";
import "@/components/generation/generation.css";
import { useCallback, useEffect, useState } from "react";
import { useProject } from "@/components/board/ProjectShell";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { api } from "@/lib/api/client";
import type { GateRule, ReviewSettings } from "@/lib/api/review";
import { isTeam, useSession } from "@/lib/session/SessionProvider";
import { useCan } from "@/lib/session/useCan";

const GRID_SIZES = [4, 6, 9, 12, 16, 20, 25];
const ROLES = ["owner", "producer", "director", "reviewer", "editor", "artist"];

/**
 * Project settings → Review: automatic checks on or off and the frame-grid size; in team mode also the
 * keyframe gate (on/off and its approver). A workspace of one never sees gate settings: its owner is the
 * approver of every gate.
 */
export function ReviewSettingsPage() {
  const { project } = useProject();
  const team = isTeam(useSession().me);
  const say = useToast();
  const canRun = useCan("review.autocheck.run", project.id);
  const pid = encodeURIComponent(project.id);
  const [settings, setSettings] = useState<ReviewSettings | null>(null);

  useEffect(() => {
    api.get<ReviewSettings>(`/projects/${pid}/review-settings`).then(setSettings, (e) =>
      say(e instanceof Error ? e.message : "Could not load the review settings.", { bad: true }),
    );
  }, [pid, say]);

  const save = async (patch: Partial<ReviewSettings>) => {
    const before = settings;
    if (settings) setSettings({ ...settings, ...patch }); // show the change at once; undone if refused
    try {
      setSettings(await api.put<ReviewSettings>(`/projects/${pid}/review-settings`, patch));
      say("Saved.");
    } catch (e) {
      setSettings(before);
      say(e instanceof Error ? e.message : "Could not save.", { bad: true });
    }
  };

  return (
    <div className="wide" data-testid="review-settings">
      <h2 className="sec">Review</h2>
      <p className="lede2">How new outputs of this project are checked before people look at them{team ? ", and who signs off a keyframe before it is animated" : ""}.</p>

      <section className="ws-panel" aria-label="Automatic checks" style={{ maxWidth: 640 }}>
        <h3>Automatic checks</h3>
        {!settings ? (
          <p className="muted small" aria-busy="true">
            Loading…
          </p>
        ) : (
          <>
            <label className="row">
              <input
                type="checkbox"
                checked={settings.autocheck_enabled}
                disabled={!canRun}
                onChange={(e) => void save({ autocheck_enabled: e.target.checked })}
              />
              Check every new keyframe and take automatically
            </label>
            <p className="hint small">
              An AI judge scores a frame grid against the rubric and puts likely failures first in the review queue. It never approves or rejects;
              with checks off you can still run one by hand on any output.
            </p>
            <label className="row small">
              Frames in a take&rsquo;s grid
              <select
                aria-label="Frames in a take's grid"
                value={settings.grid_frames}
                disabled={!canRun}
                onChange={(e) => void save({ grid_frames: Number(e.target.value) })}
              >
                {GRID_SIZES.map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            </label>
          </>
        )}
      </section>

      {team && <GateSection projectId={project.id} />}
    </div>
  );
}

function GateSection({ projectId }: { projectId: string }) {
  const say = useToast();
  const canManage = useCan("review.gates.manage", projectId);
  const pid = encodeURIComponent(projectId);
  const [gates, setGates] = useState<GateRule[] | null>(null);
  const [people, setPeople] = useState<{ user_id: string; name: string; role: string }[]>([]);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setGates(await api.get<GateRule[]>(`/projects/${pid}/review-gates`));
  }, [pid]);

  useEffect(() => {
    void load().catch((e) => say(e instanceof Error ? e.message : "Could not load the gates.", { bad: true }));
    api.get<{ user_id: string; name: string; role: string }[]>(`/projects/${pid}/members`).then(
      (ms) => setPeople(ms.filter((m) => m.role !== "client")),
      () => setPeople([]),
    );
  }, [pid, load, say]);

  const put = async (body: Record<string, unknown>, done: string) => {
    setBusy(true);
    try {
      await api.put(`/projects/${pid}/review-gates`, { gate: "keyframe_before_animate", ...body });
      await load();
      say(done);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not change the gate.", { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const g = gates?.find((x) => x.gate === "keyframe_before_animate");
  const value = g ? (g.approver_user_id ? `user:${g.approver_user_id}` : g.approver_role ? `role:${g.approver_role}` : "stage") : "stage";
  const choose = (v: string) => {
    if (v === "stage") void put({ set_approver: true, approver_user_id: null, approver_role: null }, "The gate now waits for the generation stage's approver.");
    else if (v.startsWith("user:")) void put({ set_approver: true, approver_user_id: v.slice(5) }, "Approver changed.");
    else void put({ set_approver: true, approver_role: v.slice(5) }, "Approver changed.");
  };

  return (
    <section className="ws-panel" aria-label="Review gate" data-testid="gate-settings" style={{ maxWidth: 640 }}>
      <h3>Review gate</h3>
      {!g ? (
        <p className="muted small" aria-busy="true">
          Loading…
        </p>
      ) : (
        <>
          <label className="row">
            <input type="checkbox" checked={g.enabled} disabled={!canManage || busy} onChange={(e) => void put({ enabled: e.target.checked }, e.target.checked ? "Gate on." : "Gate off.")} />
            {g.label || "Keyframe sign-off before animation"}
          </label>
          <p className="hint small">
            A keyframe version cannot be animated until the approver has approved that exact version. The animate button says what it waits for.
          </p>
          <label className="row small">
            Approver
            <select aria-label="Gate approver" value={value} disabled={!canManage || busy || !g.enabled} onChange={(e) => choose(e.target.value)}>
              <option value="stage">The generation stage&rsquo;s approver</option>
              <optgroup label="A person">
                {people.map((p) => (
                  <option key={p.user_id} value={`user:${p.user_id}`}>
                    {p.name} ({p.role})
                  </option>
                ))}
              </optgroup>
              <optgroup label="Anyone with the role">
                {ROLES.map((r) => (
                  <option key={r} value={`role:${r}`}>
                    {r}
                  </option>
                ))}
              </optgroup>
            </select>
          </label>
          <p className="small" data-testid="gate-approver">
            Waits for: <b>{g.approver.name}</b>
            {g.approver.source === "stage" ? " (from the generation stage)" : g.approver.source === "owner" ? " (the owner, no stage approver set)" : ""}
          </p>
          {!canManage && <p className="hint small">Only an owner or producer can change the gate.</p>}
        </>
      )}
    </section>
  );
}
