// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useCallback, useEffect, useId, useMemo, useState } from "react";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { Field } from "@/components/Field";
import { Input } from "@/components/Input";
import { useToast } from "@/components/Toast";
import { WorkspaceShell } from "@/components/WorkspaceShell";
import { api } from "@/lib/api/client";
import type { SpendReport, UsageEntry } from "@/lib/api/types";
import { usd } from "@/lib/people";
import { isTeam, useSession } from "@/lib/session/SessionProvider";
import { usePermissions } from "@/lib/session/useCan";

type GroupBy = "person" | "project" | "model";
const LABEL: Record<GroupBy, string> = { person: "Person", project: "Project", model: "Model" };

function isoDay(d: Date) {
  return d.toISOString().slice(0, 10);
}

/** Default range: the last 30 days, inclusive of today. */
function defaultRange() {
  const to = new Date();
  const from = new Date(to.getTime() - 29 * 86_400_000);
  return { from: isoDay(from), to: isoDay(to) };
}

function query(params: Record<string, string>) {
  return new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString();
}

function hours(n: number | string) {
  const v = Number(n);
  return v === 0 ? "—" : `${v.toFixed(2)} h`;
}

/** Spend by person, project or model for owners and producers; everyone else sees their own usage. */
export default function SpendPage() {
  const perms = usePermissions();
  if (perms === null)
    return (
      <WorkspaceShell>
        <div className="wide" aria-busy="true" />
      </WorkspaceShell>
    );
  return <WorkspaceShell>{perms.has("spend.view_all") ? <Report /> : <MyUsage canView={perms.has("spend.view_own")} />}</WorkspaceShell>;
}

function Range({ from, to, onChange }: { from: string; to: string; onChange: (r: { from: string; to: string }) => void }) {
  const id = useId();
  return (
    <div className="row" style={{ gap: 16, alignItems: "flex-start" }}>
      <Field label="From" htmlFor={`${id}-from`}>
        <Input id={`${id}-from`} type="date" value={from} max={to} onChange={(e) => onChange({ from: e.target.value, to })} />
      </Field>
      <Field label="To" htmlFor={`${id}-to`}>
        <Input id={`${id}-to`} type="date" value={to} min={from} onChange={(e) => onChange({ from, to: e.target.value })} />
      </Field>
    </div>
  );
}

function Report() {
  const { me } = useSession();
  const say = useToast();
  const team = isTeam(me);
  const [range, setRange] = useState(defaultRange);
  const [offered, setOffered] = useState<string[] | null>(null);
  // The server says which groupings make sense (no "person" in a solo workspace).
  const groupings = useMemo<GroupBy[]>(
    () => (offered ?? (team ? ["person", "project", "model"] : ["project", "model"])).filter((g): g is GroupBy => g in LABEL),
    [offered, team],
  );
  const [groupBy, setGroupBy] = useState<GroupBy>(groupings[0]);
  const [report, setReport] = useState<SpendReport | null>(null);

  useEffect(() => {
    if (!groupings.includes(groupBy)) setGroupBy(groupings[0]);
  }, [groupings, groupBy]);

  const load = useCallback(async () => {
    setReport(null);
    try {
      const r = await api.get<SpendReport>(`/spend?${query({ from: range.from, to: range.to, group_by: groupBy })}`);
      setOffered(r.groupings);
      setReport(r);
    } catch (e) {
      say(e instanceof Error ? e.message : "Could not load spend.", { bad: true });
    }
  }, [range, groupBy, say]);

  useEffect(() => {
    void load();
  }, [load, me.active_org_id]);

  const csv = `/api/spend.csv?${query({ from: range.from, to: range.to })}`;
  const label = LABEL;

  return (
    <div className="wide">
      <h1 className="big">Spend</h1>
      <p className="lede2">What model calls and generation cost, and who, which project and which model caused it.</p>
      <div className="two">
        <Card
          title={`By ${label[groupBy].toLowerCase()}`}
          meta={
            <a className="btn small" href={csv} download>
              Export CSV
            </a>
          }
        >
          <div className="tabs">
            <div role="tablist" aria-label="Group by">
              {groupings.map((g) => (
                <button
                  key={g}
                  type="button"
                  role="tab"
                  aria-selected={groupBy === g}
                  tabIndex={groupBy === g ? 0 : -1}
                  onClick={() => setGroupBy(g)}
                >
                  {label[g]}
                </button>
              ))}
            </div>
          </div>
          {report === null ? (
            <p className="muted" aria-busy="true">
              Loading…
            </p>
          ) : report.groups.length === 0 ? (
            <EmptyState>Nothing was spent in this range.</EmptyState>
          ) : (
            <div className="table-wrap">
              <table className="ledger" data-testid="spend">
                <thead>
                  <tr>
                    <th>{label[groupBy]}</th>
                    <th className="num">Entries</th>
                    <th className="num">GPU</th>
                    <th className="num">Cost</th>
                  </tr>
                </thead>
                <tbody>
                  {report.groups.map((g) => (
                    <tr key={g.key ?? "none"}>
                      <td>{g.label || <span className="muted">Not set</span>}</td>
                      <td className="num">{g.entries}</td>
                      <td className="num">{hours(g.gpu_hours)}</td>
                      <td className="num">{usd(g.cost_usd)}</td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr>
                    <td>Total</td>
                    <td className="num">{report.total.entries}</td>
                    <td className="num">{hours(report.total.gpu_hours)}</td>
                    <td className="num" data-testid="spend-total">
                      {usd(report.total.cost_usd)}
                    </td>
                  </tr>
                </tfoot>
              </table>
            </div>
          )}
          {report && report.entries.length > 0 && (
            <details style={{ marginTop: 18 }}>
              <summary className="small">The {report.total.entries} entries behind these totals</summary>
              <Entries rows={report.entries} truncated={report.entries_truncated} testId="spend-entries" person={team} />
            </details>
          )}
        </Card>
        <aside className="margin">
          <section>
            <h4>Range</h4>
            <Range from={range.from} to={range.to} onChange={setRange} />
          </section>
          <section>
            <h4>About these numbers</h4>
            <p className="hint">
              Amounts are in US dollars as each provider reports them. Entries are never edited: a refund shows up as a
              negative entry.
            </p>
          </section>
        </aside>
      </div>
    </div>
  );
}

function MyUsage({ canView }: { canView: boolean }) {
  const { me } = useSession();
  const say = useToast();
  const [range, setRange] = useState(defaultRange);
  const [report, setReport] = useState<SpendReport | null>(null);
  const rows: UsageEntry[] | null = report ? report.entries : null;

  useEffect(() => {
    if (!canView) return;
    setReport(null);
    api.get<SpendReport>(`/me/usage?${query({ from: range.from, to: range.to })}`).then(setReport, (e) => {
      setReport({ from: "", to: "", group_by: "project", groupings: [], total: { cost_usd: 0, gpu_hours: 0, entries: 0 }, groups: [], entries: [], entries_truncated: false });
      say(e instanceof Error ? e.message : "Could not load your usage.", { bad: true });
    });
  }, [range, canView, say, me.active_org_id]);

  if (!canView)
    return (
      <div className="narrow blank">
        <p>Spend is visible to the team, not to guests.</p>
      </div>
    );

  const total = report ? report.total.cost_usd : 0;

  return (
    <div className="wide">
      <h1 className="big">My usage</h1>
      <p className="lede2">The model calls and runs you started in this workspace.</p>
      <div className="two">
        <Card title="Entries" meta={rows ? usd(total) : ""}>
          {rows === null ? (
            <p className="muted" aria-busy="true">
              Loading…
            </p>
          ) : rows.length === 0 ? (
            <EmptyState>Nothing in this range.</EmptyState>
          ) : (
            <Entries rows={rows} truncated={report?.entries_truncated ?? false} testId="usage" />
          )}
        </Card>
        <aside className="margin">
          <section>
            <h4>Range</h4>
            <Range from={range.from} to={range.to} onChange={setRange} />
          </section>
        </aside>
      </div>
    </div>
  );
}

/** The entries behind a report, newest first (the API caps how many it returns). */
function Entries({ rows, truncated, testId, person }: { rows: UsageEntry[]; truncated: boolean; testId: string; person?: boolean }) {
  return (
    <div className="table-wrap">
      <table className="ledger" data-testid={testId}>
        <thead>
          <tr>
            <th>When</th>
            {person && <th>Person</th>}
            <th>Project</th>
            <th>Model</th>
            <th className="num">Cost</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td className="small">{new Date(r.at).toLocaleString()}</td>
              {person && <td>{r.person ?? <span className="muted">—</span>}</td>}
              <td>{r.project ?? <span className="muted">—</span>}</td>
              <td className="small">
                {r.provider} · {r.model}
                {!r.ok && <span className="muted"> (failed)</span>}
              </td>
              <td className="num">{usd(r.cost_usd)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {truncated && (
        <p className="muted small">
          Only the most recent entries are shown here{testId === "spend-entries" ? "; the CSV export has them all" : ""}.
        </p>
      )}
    </div>
  );
}
