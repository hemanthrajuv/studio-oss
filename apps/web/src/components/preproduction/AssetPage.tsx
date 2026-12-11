// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

// One library asset: its states, its card, its kept pictures, where it is used, and for a character the
// lock panel (descriptor, plate, five test slots with verdicts; the lock holds when every test passes).

import "./prepro.css";
import Link from "next/link";
import { useCallback, useEffect, useState, type ChangeEvent, type FormEvent } from "react";
import { Button } from "@/components/Button";
import { MediaImg } from "@/components/generation/MediaImg";
import { useToast } from "@/components/Toast";
import { libraryApi, uploadTo, type CharacterLock, type LibraryAssetDetail, type LockTest } from "@/lib/preproduction/api";
import { useCan } from "@/lib/session/useCan";
import { assetHref } from "./LibraryPage";

const msg = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

export function AssetPage({ assetId, projectId }: { assetId: string; projectId?: string }) {
  const say = useToast();
  const [a, setA] = useState<LibraryAssetDetail | null>(null);
  const [locks, setLocks] = useState<CharacterLock[]>([]);
  const [stateName, setStateName] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  // the project pictures are uploaded to: the page's project, the asset's own, or one that uses it
  const uploadProject = projectId ?? a?.project_id ?? a?.used_by[0]?.id ?? undefined;
  const canEdit = useCan("content.edit", uploadProject);
  const canApprove = useCan("content.approve", uploadProject);
  const canManage = useCan("library.manage");

  const load = useCallback(async () => {
    try {
      const d = await libraryApi.get(assetId, projectId);
      setA(d);
      setLocks(d.kind === "character" ? await libraryApi.locks(assetId) : []);
    } catch (e) {
      say(msg(e, "Could not load the asset."), { bad: true });
    }
  }, [assetId, projectId, say]);

  useEffect(() => {
    void load();
  }, [load]);

  if (!a) return <div className="pp"><div className="desk full" aria-busy="true" /></div>;

  const addState = async (e: FormEvent) => {
    e.preventDefault();
    if (!stateName.trim()) return;
    setBusy("state");
    try {
      const s = await libraryApi.addState(a.id, stateName.trim());
      setStateName("");
      say(`Added the state ${s.display_name}.`);
      await load();
    } catch (err) {
      say(msg(err, "Could not add the state."), { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const act = async (key: string, f: () => Promise<unknown>, done: string) => {
    setBusy(key);
    try {
      await f();
      say(done);
      await load();
    } catch (err) {
      say(msg(err, "That did not work."), { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const base = a.base;
  const inProject = !!projectId && (a.project_id === projectId || a.used_by.some((p) => p.id === projectId));

  return (
    <div className="pp" data-testid="asset-page">
      <div className="desk">
        <article className="page">
          <p className="hint" style={{ margin: "0 0 4px" }}>
            <Link href={projectId ? `/p/${encodeURIComponent(projectId)}/library` : "/library"}>Library</Link> · {a.kind} ·{" "}
            {a.scope === "company" ? "company library" : "this project's own"}
          </p>
          <h1 className="title">{a.display_name}</h1>
          {base && (
            <p className="lede">
              A state of <Link href={assetHref(base.id, projectId)}>{base.display_name}</Link>.
            </p>
          )}
          {a.tags.length > 0 && (
            <div className="tags" style={{ marginBottom: 14 }}>
              {a.tags.map((t) => (
                <span key={t} className="tag">
                  {t}
                </span>
              ))}
            </div>
          )}

          <h3 className="sec">States</h3>
          <ul className="vlist" aria-label="States">
            {(base ? [base, ...a.states.filter((s) => s.id !== a.id)] : a.states).map((s) => (
              <li key={s.id}>
                <Link href={assetHref(s.id, projectId)}>{s.display_name}</Link>
              </li>
            ))}
            {!a.states.length && !base && <li className="hint">No states yet (wet, night, older…).</li>}
          </ul>
          {canEdit && (
            <form onSubmit={addState} className="row" style={{ gap: 8, marginTop: 8, display: "flex" }}>
              <input className="input" aria-label="New state" placeholder="A state, e.g. wet" value={stateName} onChange={(e) => setStateName(e.target.value)} />
              <Button type="submit" busy={busy === "state"} disabled={!stateName.trim()}>
                Add state
              </Button>
            </form>
          )}

          <h3 className="sec">Card</h3>
          <p className="hint" data-testid="asset-card">
            {a.card
              ? a.card.approved_n
                ? `Card v${a.card.approved_n} is approved.`
                : "The card has no approved version yet."
              : "No card yet: it is made when the breakdown's cards are set up."}
          </p>

          <h3 className="sec">Pictures</h3>
          {a.pictures.length ? (
            <div className="pics">
              {a.pictures.map((p) => (
                <figure key={p.reference_id} className="pic" style={{ margin: 0 }}>
                  <div className="img">
                    <MediaImg id={p.media_id} alt={p.title} />
                  </div>
                  <figcaption className="body">
                    <b>{p.title}</b>
                    {p.note && <div className="hint">{p.note}</div>}
                  </figcaption>
                </figure>
              ))}
            </div>
          ) : (
            <p className="hint">No kept pictures yet.</p>
          )}

          {a.kind === "character" && (
            <LockPanel
              assetName={a.display_name}
              assetId={a.id}
              locks={locks}
              uploadProject={uploadProject}
              canEdit={canEdit}
              canApprove={canApprove}
              onChange={load}
            />
          )}
        </article>

        <aside>
          <section>
            <h4>Used in</h4>
            {a.used_by.length ? (
              <ul className="vlist">
                {a.used_by.map((p) => (
                  <li key={p.id}>
                    <Link href={`/p/${encodeURIComponent(p.id)}`}>{p.title}</Link>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="hint">No project uses it yet.</p>
            )}
            {projectId && !inProject && canEdit && (
              <Button onClick={() => act("use", () => libraryApi.use(projectId, a.id), `${a.display_name} is used in this project.`)} busy={busy === "use"}>
                Use in this project
              </Button>
            )}
          </section>
          {a.scope === "project" && !a.base_asset_id && canManage && (
            <section>
              <h4>Company library</h4>
              <p className="hint">Make it (and its states) available to every project. Its card, pictures and locks stay as they are.</p>
              <Button onClick={() => act("promote", () => libraryApi.promote(a.id), `${a.display_name} is in the company library.`)} busy={busy === "promote"}>
                Add to the company library
              </Button>
            </section>
          )}
        </aside>
      </div>
    </div>
  );
}

/** Lock versions of one character: make a version (descriptor + plate), add an image per test, judge it. */
function LockPanel({
  assetName,
  assetId,
  locks,
  uploadProject,
  canEdit,
  canApprove,
  onChange,
}: {
  assetName: string;
  assetId: string;
  locks: CharacterLock[];
  uploadProject?: string;
  canEdit: boolean;
  canApprove: boolean;
  onChange: () => Promise<void>;
}) {
  const say = useToast();
  const latest = locks.at(-1) ?? null;
  const [descriptor, setDescriptor] = useState("");
  const [plate, setPlate] = useState<File | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const open = latest && (latest.state === "testing" || latest.state === "failed");

  const make = async (e: FormEvent) => {
    e.preventDefault();
    setBusy("make");
    try {
      const plateId = plate && uploadProject ? (await uploadTo(uploadProject, plate)).id : null;
      const l = await libraryApi.newLock(assetId, descriptor.trim(), plateId);
      setDescriptor("");
      setPlate(null);
      say(`Lock v${l.n} of ${assetName} is ready for its tests.`);
      await onChange();
    } catch (err) {
      say(msg(err, "Could not make the lock."), { bad: true });
    } finally {
      setBusy(null);
    }
  };

  return (
    <section data-testid="lock-panel" aria-label="Character lock">
      <h3 className="sec">Lock</h3>
      {latest ? (
        <>
          <p>
            Lock v{latest.n}:{" "}
            <span className="lock-state" data-state={latest.state} data-testid="lock-state">
              {latest.state}
            </span>
            {latest.state === "held" && latest.held_at && <span className="hint"> since {new Date(latest.held_at).toLocaleDateString()}</span>}
          </p>
          <div className="lock-head">
            {latest.plate_media_id && (
              <div className="pic plate">
                <div className="img">
                  <MediaImg id={latest.plate_media_id} alt={`${assetName} plate`} />
                </div>
                <div className="body hint">Plate</div>
              </div>
            )}
            <blockquote className="descriptor" data-testid="descriptor">
              {latest.descriptor}
            </blockquote>
          </div>
          {latest.notes.length > 0 && (
            <ul className="vlist" aria-label="Failed tests">
              {latest.notes.map((n) => (
                <li key={n} className="warn">
                  {n}
                </li>
              ))}
            </ul>
          )}
          <div className="pics" style={{ marginTop: 12 }} aria-label="Tests">
            {latest.tests.map((t) => (
              <TestSlot key={t.idx} lock={latest} test={t} open={!!open} uploadProject={uploadProject} canEdit={canEdit} canApprove={canApprove} onChange={onChange} />
            ))}
          </div>
          {locks.length > 1 && (
            <p className="hint">
              Earlier versions:{" "}
              {locks
                .slice(0, -1)
                .map((l) => `v${l.n} ${l.state}`)
                .join(", ")}
            </p>
          )}
        </>
      ) : (
        <p className="hint">No lock yet. A lock is the descriptor and plate used word for word in every shot of {assetName}.</p>
      )}

      {canEdit && (
        <form onSubmit={make} className="panel" style={{ marginTop: 14 }} aria-label="New lock version">
          <div className="field">
            <label htmlFor="lock-descriptor">{latest ? "New version: descriptor" : "Descriptor"}</label>
            <textarea
              id="lock-descriptor"
              value={descriptor}
              onChange={(e) => setDescriptor(e.target.value)}
              placeholder="Leave empty to start from the approved card's Look section."
            />
          </div>
          <div className="field">
            <label htmlFor="lock-plate">Plate (optional)</label>
            <input id="lock-plate" type="file" accept="image/*" disabled={!uploadProject} onChange={(e) => setPlate(e.target.files?.[0] ?? null)} />
            {!uploadProject && <p className="hint">Use the character in a project to upload pictures.</p>}
          </div>
          <Button type="submit" variant={latest ? "default" : "primary"} busy={busy === "make"}>
            {latest ? `Make lock v${latest.n + 1}` : "Make lock v1"}
          </Button>
        </form>
      )}
    </section>
  );
}

function TestSlot({
  lock,
  test,
  open,
  uploadProject,
  canEdit,
  canApprove,
  onChange,
}: {
  lock: CharacterLock;
  test: LockTest;
  open: boolean;
  uploadProject?: string;
  canEdit: boolean;
  canApprove: boolean;
  onChange: () => Promise<void>;
}) {
  const say = useToast();
  const [busy, setBusy] = useState<string | null>(null);
  const [failing, setFailing] = useState(false);
  const [note, setNote] = useState("");

  const run = async (key: string, f: () => Promise<unknown>) => {
    setBusy(key);
    try {
      await f();
      await onChange();
      setFailing(false);
      setNote("");
    } catch (err) {
      say(msg(err, "That did not work."), { bad: true });
    } finally {
      setBusy(null);
    }
  };

  const upload = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || !uploadProject) return;
    void run("upload", async () => libraryApi.testImage(lock.id, test.idx, (await uploadTo(uploadProject, file)).id));
  };

  return (
    <div className="pic" data-test={test.purpose} data-verdict={test.verdict}>
      <div className="img">
        <MediaImg id={test.media_id} alt={test.purpose} placeholder="No image" />
      </div>
      <div className="body">
        <b>{test.purpose}</b>
        <div className="hint" style={{ margin: "2px 0" }}>
          {test.hint}
        </div>
        <div data-testid="verdict" className="verdict" data-verdict={test.verdict}>
          {test.media_id ? (test.verdict === "pending" ? "waiting for a verdict" : test.verdict) : "no image yet"}
        </div>
        {test.note && <div className="warn">{test.note}</div>}
        {open && canEdit && uploadProject && (
          <label className="btn small" style={{ display: "inline-block", marginTop: 6 }} aria-busy={busy === "upload" || undefined}>
            {test.media_id ? "Replace" : "Upload"}
            <input type="file" accept="image/*" className="sr-only" aria-label={`Image for ${test.purpose}`} onChange={upload} />
          </label>
        )}
        {open && canApprove && test.media_id && !failing && (
          <div className="row" style={{ display: "flex", gap: 4, marginTop: 6 }}>
            <Button size="small" onClick={() => run("pass", () => libraryApi.verdict(lock.id, test.idx, "pass"))} busy={busy === "pass"} aria-label={`Pass ${test.purpose}`}>
              Pass
            </Button>
            <Button size="small" variant="quiet" onClick={() => setFailing(true)} aria-label={`Fail ${test.purpose}`}>
              Fail
            </Button>
          </div>
        )}
        {failing && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void run("fail", () => libraryApi.verdict(lock.id, test.idx, "fail", note));
            }}
          >
            <input className="input" aria-label={`What is wrong with ${test.purpose}`} value={note} onChange={(e) => setNote(e.target.value)} placeholder="What is wrong" />
            <Button size="small" type="submit" busy={busy === "fail"} disabled={!note.trim()}>
              Mark failed
            </Button>
          </form>
        )}
      </div>
    </div>
  );
}
