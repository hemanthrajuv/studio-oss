// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button } from "@/components/Button";
import { Dialog } from "@/components/Dialog";
import { QuoteDialog } from "@/components/generation/QuoteDialog";
import { useToast } from "@/components/Toast";
import { api } from "@/lib/api/client";
import type { Quote } from "@/lib/api/generation";
import { usd, type ModelRow } from "@/lib/api/learning";

type ScenarioQuote = {
  quote_id: string;
  cases: number;
  outputs: number;
  total_usd: string;
  paid: boolean;
  warnings: unknown[];
  prompt_key: string;
  eval_set_ref: string;
};

/**
 * "Compare in arena" on model picks (evals-and-arena 5.5): pick 2 to 6 of the scenario's models, see the quote for
 * one variant run over the scenario's eval set, approve it, and the blind pool is made from that run straight away
 * (it opens once the run is done).
 */
export function ModelsArenaDialog({
  scenario,
  scenarioLabel,
  models,
  onClose,
}: {
  scenario: string;
  scenarioLabel: string;
  models: ModelRow[];
  onClose: () => void;
}) {
  const router = useRouter();
  const say = useToast();
  const [chosen, setChosen] = useState<string[]>(models.slice(0, 2).map((m) => m.model_id));
  const [projects, setProjects] = useState<{ id: string; title: string }[]>([]);
  const [project, setProject] = useState("");
  const [quote, setQuote] = useState<ScenarioQuote | null>(null);
  const [paid, setPaid] = useState<Quote | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.get<{ id: string; title: string }[]>("/projects").then(
      (ps) => {
        setProjects(ps);
        setProject((p) => p || ps[0]?.id || "");
      },
      () => setProjects([]),
    );
  }, []);

  const toggle = (id: string) => setChosen((c) => (c.includes(id) ? c.filter((x) => x !== id) : c.length < 6 ? [...c, id] : c));

  const getQuote = async () => {
    setBusy(true);
    setError(null);
    try {
      setQuote(
        await api.post<ScenarioQuote>("/arena/scenario-quote", {
          scenario_key: scenario,
          project_id: project,
          models: chosen,
        }),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not quote the comparison.");
    } finally {
      setBusy(false);
    }
  };

  // run first, then the pool on that run: the pool waits ("preparing") until the run's outputs exist
  const start = async () => {
    if (!quote) return;
    setBusy(true);
    setError(null);
    try {
      const run = await api.post<{ id: string }>("/evals/runs", {
        quote_id: quote.quote_id,
      });
      const pool = await api.post<{ id: string }>("/arena/pools", {
        title: `${scenarioLabel}: ${chosen.length} models`,
        source: "eval_run",
        source_ref: run.id,
        scenario_key: scenario,
      });
      say("Making the outputs; voting opens when they are ready.");
      router.push(`/arena/vote?pool=${pool.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start the comparison.");
      setBusy(false);
    }
  };

  const yes = async () => {
    if (!quote) return;
    if (!quote.paid) return start();
    setPaid(await api.get<Quote>(`/quotes/${quote.quote_id}`));
  };

  if (paid)
    return (
      <QuoteDialog
        quote={paid}
        onClose={() => setPaid(null)}
        onAccepted={async () => {
          setPaid(null);
          await start();
        }}
      />
    );

  return (
    <Dialog open onClose={onClose} title="Compare models blind">
      <div data-testid="models-arena-dialog" style={{ display: "grid", gap: 12 }}>
        <p className="small muted">
          Each chosen model makes the same {scenarioLabel.toLowerCase()} cases; people then pick the better of two without knowing which
          model made which.
        </p>
        <fieldset disabled={!!quote}>
          <legend className="small">Models (2 to 6)</legend>
          {models.map((m) => (
            <label key={m.model_id} style={{ display: "block" }}>
              <input type="checkbox" checked={chosen.includes(m.model_id)} onChange={() => toggle(m.model_id)} /> {m.label}
            </label>
          ))}
        </fieldset>
        <label>
          Charge to project{" "}
          <select aria-label="Charge to project" value={project} disabled={!!quote} onChange={(e) => setProject(e.target.value)}>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title}
              </option>
            ))}
          </select>
        </label>
        {quote && (
          <div className="nums" data-testid="models-arena-quote">
            <div>
              <b>{quote.cases}</b>
              <span>cases from {quote.eval_set_ref}</span>
            </div>
            <div>
              <b>{quote.outputs}</b>
              <span>outputs with {quote.prompt_key}</span>
            </div>
            <div>
              <b>{usd(quote.total_usd)}</b>
              <span>in all, AI judge included</span>
            </div>
          </div>
        )}
        {error && (
          <p className="err" role="alert">
            {error}
          </p>
        )}
        <div className="row" style={{ gap: 8 }}>
          {!quote ? (
            <Button variant="primary" busy={busy} disabled={chosen.length < 2 || !project} onClick={getQuote}>
              Get a quote
            </Button>
          ) : (
            <>
              <Button variant="primary" busy={busy} onClick={yes}>
                {quote.paid ? `Approve ${usd(quote.total_usd)} and compare` : "Make the outputs and compare"}
              </Button>
              <Button variant="quiet" onClick={() => setQuote(null)}>
                Change
              </Button>
            </>
          )}
          <Button variant="quiet" onClick={onClose}>
            Cancel
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
