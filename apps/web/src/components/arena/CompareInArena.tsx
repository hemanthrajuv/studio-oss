// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/Button";
import { useToast } from "@/components/Toast";
import { api } from "@/lib/api/client";
import { useCan } from "@/lib/session/useCan";

/** POST /arena/pools: the API works out what is compared (prompt, scenario or shot) from the source. */
export type PoolSource = {
  title: string;
  source: "eval_run" | "take_pair";
  source_ref: string;
  scenario_key?: string;
};

/**
 * "Compare in arena" / "Compare blind" (evals-and-arena 5.5): makes a blind pool from finished outputs and opens
 * the vote view on it. Needs arena.manage; anyone else sees nothing.
 */
export function CompareInArena({
  pool,
  label = "Compare in arena",
  size = "small",
}: {
  pool: PoolSource;
  label?: string;
  size?: "small" | "default";
}) {
  const canManage = useCan("arena.manage");
  const router = useRouter();
  const say = useToast();
  const [busy, setBusy] = useState(false);
  if (!canManage) return null;

  const go = async () => {
    setBusy(true);
    try {
      const p = await api.post<{ id: string; status: string }>("/arena/pools", pool);
      say(p.status === "preparing" ? "Preparing blind copies; voting opens in a moment." : "Comparison ready.");
      router.push(`/arena/vote?pool=${p.id}`);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not start the comparison.");
      setBusy(false);
    }
  };

  return (
    <Button variant="quiet" size={size} busy={busy} onClick={go} data-testid="compare-in-arena">
      {label}
    </Button>
  );
}
