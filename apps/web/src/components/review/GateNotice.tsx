// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useState } from "react";
import { Button } from "@/components/Button";
import { ApiError } from "@/lib/api/client";
import { gateBlocked, gateSentence, type GateBlocked, type GateState } from "@/lib/api/review";
import { useSession } from "@/lib/session/SessionProvider";

/**
 * The keyframe gate on an Animate button. While the gate's approver has not approved this exact version,
 * the button is disabled and says which version waits for whom. When the server refuses anyway (409
 * `gate_blocked`, e.g. the approver changed meanwhile), its explanation shows inline the same way.
 * `onAnimate` is the takes-and-edits animate action; without it only the gate's state is shown.
 */
export function AnimateGate({
  gate,
  label,
  onAnimate,
  busy,
}: {
  gate: GateState | null | undefined;
  label: string;
  onAnimate?: () => Promise<void>;
  busy?: boolean;
}) {
  const me = useSession().me.user.id;
  const [refused, setRefused] = useState<GateBlocked | null>(null);
  const [other, setOther] = useState<string | null>(null);
  if (!gate) return null;
  const closed = gate.enabled && !gate.open;
  const why = refused ? refused.message || gateSentence(refused.version.label, refused.approver, me) : closed ? gateSentence(label, gate.approver, me) : null;

  const press = async () => {
    if (!onAnimate) return;
    setRefused(null);
    setOther(null);
    try {
      await onAnimate();
    } catch (e) {
      const g = e instanceof ApiError && e.status === 409 ? gateBlocked(e.body) : null;
      if (g) setRefused(g);
      else setOther(e instanceof ApiError ? e.message : "Could not start the animation.");
    }
  };

  return (
    <div className="rv-gate" data-testid="animate-gate">
      {(onAnimate || closed) && (
        <div className="row">
          <Button variant="primary" disabled={closed || !!refused} onClick={() => void press()} busy={busy} aria-describedby={why ? "gate-why" : undefined}>
            Animate
          </Button>
        </div>
      )}
      {other && (
        <p className="why" role="alert" data-testid="animate-refused">
          {other}
        </p>
      )}
      {why ? (
        <p id="gate-why" className="why" role="status" data-testid="gate-blocked">
          {why}
        </p>
      ) : gate.enabled ? (
        <p className="ok">Signed off by {gate.approver.id === me ? "you" : gate.approver.name}: ready to animate.</p>
      ) : (
        <p className="small muted">The keyframe gate is off for this project.</p>
      )}
    </div>
  );
}
