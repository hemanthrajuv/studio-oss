// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// Cards: one per character, location, prop and scene of the approved breakdown (and the music card),
// in suggested order with their status and the next one to do. A card page shows its versions, the
// open notes that drive the next revision, a hand edit, quote-first drafting and approval; for
// characters, locations and props the References panel (research findings to keep or skip) sits beside.

import "./prepro.css";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { useToast } from "@/components/Toast";
import { Prose } from "@/components/writing/DocView";
import { preproApi, type CardDetail, type CardRow, type CardsList, type CardVersion, type Note } from "@/lib/preproduction/api";
import { useCan } from "@/lib/session/useCan";
import { QuotedRun } from "./QuotedRun";

const msg = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);
const KIND_ORDER: [string, string][] = [
  ["character", "Characters"],
  ["location", "Locations"],
  ["prop", "Props"],
  ["scene", "Scenes"],
  ["music", "Music"],
];
const STATUS: Record<string, string> = { empty: "not started", working: "drafting…", review: "to review", approved: "approved", needs_a_look: "needs a look" };

export const cardHref = (projectId: string, key: string) => `/p/${encodeURIComponent(projectId)}/cards/${encodeURIComponent(key)}`;

export function CardsPage({ projectId }: { projectId: string }) {
  const pp = useMemo(() => preproApi(projectId), [projectId]);
  const say = useToast();
  const canEdit = useCan("content.edit", projectId);
  const [list, setList] = useState<CardsList | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setList(await pp.cards());
    } catch (e) {
      say(msg(e, "Could not load the cards."), { bad: true });
    }
  }, [pp, say]);

  useEffect(() => {
    void load();
  }, [load]);

  const setup = async () => {
    setBusy(true);
    try {
      const before = list?.cards.length ?? 0;
      const r = await pp.setupCards();
      setList(r);
      const made = r.cards.length - before;
      say(made > 0 ? `Set up ${made} card${made === 1 ? "" : "s"}.` : "Every card of the breakdown is already set up.");
    } catch (e) {
      say(msg(e, "Could not set up the cards."), { bad: true });
    } finally {
      setBusy(false);
    }
  };

  const cards = list?.cards ?? [];
  const done = cards.filter((c) => c.status === "approved").length;

  return (
    <div className="pp" data-testid="cards-page">
      <div className="desk">
        <article className="page">
          <h1 className="title">Cards</h1>
          <p className="lede">
            A card for every character, location, prop and scene of the approved breakdown.{" "}
            {cards.length > 0 && (
              <span>
                {done} of {cards.length} approved.
              </span>
            )}
          </p>
          {list === null ? (
            <div aria-busy="true" />
          ) : !cards.length ? (
            <EmptyState>No cards yet. Set them up from the approved breakdown.</EmptyState>
          ) : (
            KIND_ORDER.map(([kind, plural]) => {
              const rows = cards.filter((c) => c.kind === kind);
              if (!rows.length) return null;
              return (
                <section key={kind} aria-label={plural}>
                  <h3 className="sec">{plural}</h3>
                  <ul className="cards-list">
                    {rows.map((c) => (
                      <li key={c.key} data-card={c.key} data-status={c.status}>
                        <Link href={cardHref(projectId, c.key)}>{c.title}</Link>
                        <span className="hint" style={{ margin: 0 }}>
                          {STATUS[c.status] ?? c.status}
                          {c.approved_n ? ` · v${c.approved_n} approved` : c.latest_n ? ` · v${c.latest_n}` : ""}
                          {c.shared ? " · shared from the company library" : ""}
                        </span>
                        {c.next && <span className="flag-tab">next</span>}
                        {c.needs_a_look_reason && <div className="warn">{c.needs_a_look_reason}</div>}
                      </li>
                    ))}
                  </ul>
                </section>
              );
            })
          )}
        </article>
        <aside>
          {canEdit && (
            <section>
              <h4>Set up</h4>
              <p className="hint">Creates the cards of the approved breakdown that do not exist yet; existing cards are left as they are.</p>
              <Button variant={cards.length ? "default" : "primary"} onClick={setup} busy={busy}>
                Set up the cards
              </Button>
            </section>
          )}
          {list?.next && (
            <section>
              <h4>Next</h4>
              <Link href={cardHref(projectId, list.next)}>{cards.find((c) => c.key === list.next)?.title ?? list.next}</Link>
            </section>
          )}
        </aside>
      </div>
    </div>
  );
}

export function CardPage({ projectId, cardKey, side }: { projectId: string; cardKey: string; side?: (card: CardRow, onChange: () => void) => ReactNode }) {
  const pp = useMemo(() => preproApi(projectId), [projectId]);
  const say = useToast();
  const canEdit = useCan("content.edit", projectId);
  const canApprove = useCan("content.approve", projectId);
  const [d, setD] = useState<CardDetail | null>(null);
  const [pick, setPick] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  const load = useCallback(async () => {
    try {
      setD(await pp.card(cardKey));
      setTick((t) => t + 1);
    } catch (e) {
      say(msg(e, "Could not load the card."), { bad: true });
    }
  }, [pp, cardKey, say]);

  useEffect(() => {
    void load();
  }, [load]);

  // poll while a draft is being written
  useEffect(() => {
    if (d?.card.status !== "working") return;
    const t = setInterval(load, 2500);
    return () => clearInterval(t);
  }, [d?.card.status, load]);

  if (!d) return <div className="pp"><div className="desk" aria-busy="true" /></div>;
  const versions = d.versions;
  const latest = versions.at(-1) ?? null;
  const shown: CardVersion | null = versions.find((v) => v.id === pick) ?? latest;
  const card = d.card;

  const approve = async () => {
    if (!shown) return;
    setBusy("approve");
    try {
      await pp.approve(shown.id);
      say(`${card.title} v${shown.n} is approved.`);
      setPick(null);
      await load();
    } catch (e) {
      say(msg(e, "Could not approve it."), { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const saveEdit = async (e: FormEvent) => {
    e.preventDefault();
    if (editing === null) return;
    setBusy("edit");
    try {
      const v = await pp.editCard(cardKey, editing);
      say(`Saved ${card.title} v${v.n}.`);
      setEditing(null);
      setPick(null);
      await load();
    } catch (err) {
      say(msg(err, "Could not save the edit."), { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const prompts = ((shown?.data as { prompts?: { label?: string; prompt?: string }[] } | null)?.prompts ?? []).filter((p) => p.prompt);

  return (
    <div className="pp" data-testid="card-page">
      <div className="desk">
        <article className="page">
          <p className="hint" style={{ margin: "-20px 0 6px" }}>
            <Link href={`/p/${encodeURIComponent(projectId)}/cards`}>Cards</Link> · {card.kind}
            {card.shared && " · shared from the company library"}
          </p>
          <div className="page-head" style={{ marginTop: 0 }}>
            <span>
              <b>{card.title}</b>
              {shown ? `, version ${shown.n}` : ""} · <span data-testid="card-status">{STATUS[card.status] ?? card.status}</span>
            </span>
            {shown && card.approved_version_id === shown.id && <span className="stamp-mark" data-testid="card-approved">Approved</span>}
          </div>
          {card.needs_a_look_reason && <p className="warn">{card.needs_a_look_reason}</p>}

          {editing !== null ? (
            <form onSubmit={saveEdit}>
              <textarea aria-label="Card text" className="input" style={{ width: "100%", minHeight: 360, fontFamily: "var(--prose)" }} value={editing} onChange={(e) => setEditing(e.target.value)} />
              <div style={{ display: "flex", gap: 6, marginTop: 8 }}>
                <Button type="submit" variant="primary" busy={busy === "edit"}>
                  Save as a new version
                </Button>
                <Button variant="quiet" onClick={() => setEditing(null)}>
                  Cancel
                </Button>
              </div>
            </form>
          ) : shown ? (
            <>
              <Prose body={shown.body} />
              {prompts.length > 0 && (
                <>
                  <h3 className="sec">Prompts</h3>
                  <ul className="vlist" aria-label="Prompts">
                    {prompts.map((p, i) => (
                      <li key={i}>
                        <b>{p.label}</b>
                        <div className="hint" style={{ whiteSpace: "pre-wrap" }}>
                          {p.prompt}
                        </div>
                      </li>
                    ))}
                  </ul>
                </>
              )}
              <CardNotes projectId={projectId} version={shown} canEdit={canEdit} refresh={tick} />
            </>
          ) : (
            <EmptyState>No version yet. Draft the card with the model, or write it yourself.</EmptyState>
          )}
        </article>

        <aside>
          {canEdit && (
            <section>
              <h4>{latest ? "Revise" : "Draft"}</h4>
              {latest && <p className="hint">A revision answers the open notes on v{latest.n}.</p>}
              <QuotedRun
                label={latest ? `Revise from v${latest.n}` : "Draft the card"}
                quote={() => pp.cardEstimate(cardKey, latest?.id)}
                run={(max) => pp.draftCard(cardKey, max, latest?.id)}
                onDone={() => void load()}
                variant={latest ? "default" : "primary"}
                disabled={card.status === "working"}
                quoteKey={latest?.id}
              />
              {editing === null && (
                <Button variant="quiet" onClick={() => setEditing(shown?.body ?? "")} style={{ marginTop: 6 }}>
                  {shown ? "Edit by hand" : "Write it by hand"}
                </Button>
              )}
            </section>
          )}
          {canApprove && shown && card.approved_version_id !== shown.id && (
            <section data-testid="card-approve">
              <h4>Approve</h4>
              <Button variant="stamp" onClick={approve} busy={busy === "approve"}>
                Approve version {shown.n}
              </Button>
            </section>
          )}
          {side?.(card, load)}
          <section>
            <h4>Versions</h4>
            <ul className="vlist" aria-label="Versions">
              {versions
                .slice()
                .reverse()
                .map((v) => (
                  <li key={v.id}>
                    <button type="button" aria-current={v.id === shown?.id} onClick={() => setPick(v.id)}>
                      v{v.n} · {v.by_model ? "model" : "by you"}
                      {v.approved ? " · approved" : ""}
                    </button>
                  </li>
                ))}
              {!versions.length && <li className="hint">None yet.</li>}
            </ul>
          </section>
        </aside>
      </div>
    </div>
  );
}

function CardNotes({ projectId, version, canEdit, refresh }: { projectId: string; version: CardVersion; canEdit: boolean; refresh: number }) {
  const pp = useMemo(() => preproApi(projectId), [projectId]);
  const say = useToast();
  const [notes, setNotes] = useState<Note[] | null>(null);
  const [text, setText] = useState("");

  useEffect(() => {
    pp.notes(version.id).then(setNotes, () => setNotes([]));
  }, [pp, version.id, refresh]);

  const add = async (e: FormEvent) => {
    e.preventDefault();
    if (!text.trim()) return;
    try {
      await pp.addNote(version.id, text.trim());
      setText("");
      setNotes(await pp.notes(version.id));
    } catch (err) {
      say(msg(err, "Could not add the note."), { bad: true });
    }
  };

  return (
    <section aria-label="Notes">
      <h3 className="sec">Notes on v{version.n}</h3>
      <ul className="vlist">
        {(notes ?? []).map((n) => (
          <li key={n.id} style={n.done_by_version_id ? { opacity: 0.6 } : undefined}>
            {n.text}
            <span className="hint"> · {n.by?.name ?? ""}{n.done_by_n ? ` · answered in v${n.done_by_n}` : ""}</span>
          </li>
        ))}
        {notes && !notes.length && <li className="hint">No notes.</li>}
      </ul>
      {canEdit && (
        <form onSubmit={add} style={{ display: "flex", gap: 6, marginTop: 8 }}>
          <input className="input" style={{ flex: 1 }} aria-label="New note" placeholder="A note for the next revision" value={text} onChange={(e) => setText(e.target.value)} />
          <Button type="submit" disabled={!text.trim()}>
            Add note
          </Button>
        </form>
      )}
    </section>
  );
}
