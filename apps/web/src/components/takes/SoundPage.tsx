// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import "@/components/generation/generation.css";
import "./takes.css";
import { useCallback, useEffect, useRef, useState } from "react";
import { useProject } from "@/components/board/ProjectShell";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { Tabs } from "@/components/Tabs";
import { useToast } from "@/components/Toast";
import { QuoteDialog } from "@/components/generation/QuoteDialog";
import { api, ApiError } from "@/lib/api/client";
import { refusal, type Quote } from "@/lib/api/generation";
import { libraryApi, type LibraryAsset } from "@/lib/preproduction/api";
import { useCan } from "@/lib/session/useCan";
import { OPEN, secs, useMediaUrl, useTeam, type AudioClip, type MusicCue, type SoundQuoteStarted, type Voice, type VoiceLine } from "./api";

/**
 * Project → Sound: voices designed once per character (candidates, keep one as the reference, versions),
 * lines proposed from the breakdown and cloned from that reference, and music cues from the music card's
 * cue sheet. Every paid run goes through a quote; every clip records where it belongs on the timeline.
 */
export function SoundPage() {
  const { project } = useProject();
  const say = useToast();
  const canRun = useCan("generation.run", project.id);
  const canAudio = useCan("audio.edit", project.id);
  const team = useTeam(project.id);
  const pid = encodeURIComponent(project.id);
  const [characters, setCharacters] = useState<LibraryAsset[]>([]);
  const [voices, setVoices] = useState<Voice[] | null>(null);
  const [lines, setLines] = useState<VoiceLine[]>([]);
  const [cues, setCues] = useState<MusicCue[]>([]);
  const [clips, setClips] = useState<AudioClip[]>([]);
  const [quote, setQuote] = useState<Quote | null>(null);

  const seq = useRef(0);
  const load = useCallback(async () => {
    const n = ++seq.current;
    const [vs, ls, cs, cl] = await Promise.all([
      api.get<Voice[]>(`/projects/${pid}/voices`),
      api.get<VoiceLine[]>(`/projects/${pid}/voice-lines`),
      api.get<MusicCue[]>(`/projects/${pid}/music-cues`).catch(() => [] as MusicCue[]),
      api.get<AudioClip[]>(`/projects/${pid}/audio-clips`),
    ]);
    if (n !== seq.current) return;
    setVoices(vs);
    setLines(ls);
    setCues(cs);
    setClips(cl);
  }, [pid]);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const [chars] = await Promise.all([libraryApi.list({ kind: "character", projectId: project.id }).catch(() => [] as LibraryAsset[]), load()]);
        if (alive) setCharacters(chars);
      } catch (e) {
        if (alive) say(e instanceof Error ? e.message : "Could not load sound.", { bad: true });
      }
    })();
    return () => {
      alive = false;
    };
  }, [project.id, load, say]);

  const pending = !!voices?.some((v) => OPEN.has(v.job_state ?? "")) || clips.some((c) => OPEN.has(c.state));
  useEffect(() => {
    if (!pending) return;
    const t = setInterval(() => void load().catch(() => undefined), 1500);
    return () => clearInterval(t);
  }, [pending, load]);

  /** A quote route: free runs start at once; paid ones show the quote and wait for a yes. */
  const quoted = async (path: string, body: Record<string, unknown>, what: string) => {
    try {
      const r = await api.post<SoundQuoteStarted>(path, { via: "app", ...body });
      if (r.started) {
        say(`${what} queued.`);
        await load();
      } else setQuote(r.quote);
    } catch (e) {
      fail(e, "Could not get a quote.");
    }
  };
  const fail = (e: unknown, fallback: string) => {
    const r = e instanceof ApiError ? refusal(e.body) : {};
    say(r.message ?? (e instanceof Error ? e.message : fallback), { bad: true });
  };
  const chooseClip = async (c: AudioClip) => {
    try {
      await api.post(`/audio-clips/${c.id}/choose`);
      await load();
    } catch (e) {
      fail(e, "Could not choose it.");
    }
  };

  const nameOf = (id: string | null | undefined) => characters.find((c) => c.id === id)?.name ?? (id ? "a character" : "nobody yet");
  const env = { team: !!team, canRun, canAudio, quoted, fail, load, chooseClip, nameOf };

  return (
    <div className="wide" data-testid="sound-page">
      <h2 className="sec">Sound</h2>
      <p className="lede2">
        A voice is designed once per character and every line is cloned from it. Music cues come from the music card&rsquo;s cue sheet. Each clip remembers where it belongs on
        the timeline.
      </p>
      {!voices ? (
        <div aria-busy="true" />
      ) : (
        <div className="sound-tabs">
          <Tabs
            label="Sound"
            items={[
              { id: "voices", label: "Voices", content: <Voices env={env} characters={characters} voices={voices} pid={pid} /> },
              { id: "lines", label: "Lines", content: <Lines env={env} characters={characters} lines={lines} clips={clips} voices={voices} pid={pid} /> },
              { id: "music", label: "Music cues", content: <Cues env={env} cues={cues} clips={clips} pid={pid} /> },
            ]}
          />
        </div>
      )}
      <QuoteDialog
        quote={quote}
        onClose={() => setQuote(null)}
        onAccepted={async (r) => {
          setQuote(null);
          say(r.job_ids.length === 1 ? "Running." : `${r.job_ids.length} runs queued.`);
          await load();
        }}
      />
    </div>
  );
}

interface Env {
  team: boolean;
  canRun: boolean;
  canAudio: boolean;
  quoted: (path: string, body: Record<string, unknown>, what: string) => Promise<void>;
  fail: (e: unknown, fallback: string) => void;
  load: () => Promise<void>;
  chooseClip: (c: AudioClip) => Promise<void>;
  nameOf: (id: string | null | undefined) => string;
}

// ---- voices ----------------------------------------------------------------------------------------

function Voices({ env, characters, voices, pid }: { env: Env; characters: LibraryAsset[]; voices: Voice[]; pid: string }) {
  if (characters.length === 0 && voices.length === 0)
    return <p className="hint">No characters in this project yet. Add them in the library; each gets one designed voice.</p>;
  const ids = [...new Set([...characters.map((c) => c.id), ...voices.map((v) => v.character_asset_id)])];
  return (
    <div data-testid="voices">
      {ids.map((id) => (
        <VoiceCard key={id} env={env} characterId={id} versions={voices.filter((v) => v.character_asset_id === id)} pid={pid} />
      ))}
    </div>
  );
}

function VoiceCard({ env, characterId, versions, pid }: { env: Env; characterId: string; versions: Voice[]; pid: string }) {
  const say = useToast();
  const latest = versions[versions.length - 1] ?? null;
  const kept = [...versions].reverse().find((v) => v.state === "kept") ?? null;
  const [desc, setDesc] = useState(latest?.description ?? "");
  const [count, setCount] = useState(3);
  const [busy, setBusy] = useState<string | null>(null);
  const name = env.nameOf(characterId);
  // a new description is a new version; designing runs on the newest version
  const changed = desc.trim() !== (latest?.description ?? "").trim();
  const designing = OPEN.has(latest?.job_state ?? "");

  const describe = async () => {
    setBusy("describe");
    try {
      await api.post<Voice>(`/projects/${pid}/voices`, { character_asset_id: characterId, description: desc.trim() });
      say(`${name}'s voice described as version ${(latest?.n ?? 0) + 1}.`);
      await env.load();
    } catch (e) {
      env.fail(e, "Could not save the description.");
    } finally {
      setBusy(null);
    }
  };
  const keep = async (v: Voice, media: string) => {
    setBusy(`keep:${media}`);
    try {
      await api.post<Voice>(`/voices/${v.id}/keep`, { media_id: media });
      say(`Kept as ${name}'s voice (version ${v.n}).`);
      await env.load();
    } catch (e) {
      env.fail(e, "Could not keep it.");
    } finally {
      setBusy(null);
    }
  };

  const candidates = (latest?.candidates ?? []) as { media_id: string; n: number; seed?: number | null }[];
  return (
    <section className="voice-card" aria-label={`${name}'s voice`} data-testid="voice-card">
      <h3>
        {name}{" "}
        {kept ? <Badge tone="stamp">voice v{kept.n} kept</Badge> : latest ? <Badge tone="flag">not kept yet</Badge> : <Badge>no voice</Badge>}
      </h3>
      {kept?.reference_media_id && (
        <p className="small row">
          Reference: <AudioPlayer mediaId={kept.reference_media_id} label={`${name}'s voice reference`} />
        </p>
      )}
      <label className="field">
        <span className="small">Description (age, timbre, accent, pace)</span>
        <textarea className="note" rows={2} aria-label={`${name}'s voice description`} value={desc} readOnly={!env.canAudio} onChange={(e) => setDesc(e.target.value)} />
      </label>
      <div className="row" style={{ marginTop: 8 }}>
        {env.canAudio && (changed || !latest) && (
          <Button onClick={() => void describe()} busy={busy === "describe"} disabled={!desc.trim()}>
            {latest ? `Save as version ${latest.n + 1}` : "Save description"}
          </Button>
        )}
        {env.canRun && latest && !changed && latest.state !== "superseded" && (
          <>
            <label className="row small">
              Takes
              <select aria-label="How many voice takes" value={count} onChange={(e) => setCount(Number(e.target.value))}>
                {[1, 2, 3, 4, 6].map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            </label>
            <Button variant="primary" busy={busy === "design"} disabled={designing} onClick={async () => {
              setBusy("design");
              await env.quoted(`/voices/${latest.id}/design/quote`, { count }, "Voice takes");
              setBusy(null);
            }}>
              Design {name}&rsquo;s voice
            </Button>
          </>
        )}
        {designing && <span className="small muted">Designing…</span>}
        {latest?.error && <span className="err small">{latest.error}</span>}
      </div>
      {candidates.length > 0 && latest && (
        <ul className="candidates" aria-label={`Candidates for version ${latest.n}`}>
          {candidates.map((c) => {
            const isKept = latest.reference_media_id === c.media_id;
            return (
              <li key={c.media_id} data-testid="voice-candidate">
                <span>Take {c.n}</span>
                <AudioPlayer mediaId={c.media_id} label={`${name} voice take ${c.n}`} />
                {isKept ? (
                  <Badge tone="stamp">kept</Badge>
                ) : (
                  env.canAudio && (
                    <Button size="small" busy={busy === `keep:${c.media_id}`} onClick={() => void keep(latest, c.media_id)}>
                      Keep take {c.n}
                    </Button>
                  )
                )}
                {env.team && c.seed !== undefined && c.seed !== null && <span className="small muted">seed {c.seed}</span>}
              </li>
            );
          })}
        </ul>
      )}
      {versions.length > 1 && (
        <p className="small muted" style={{ marginTop: 8 }}>
          Versions: {versions.map((v) => `v${v.n} ${v.state}`).join(" · ")}
        </p>
      )}
    </section>
  );
}

// ---- lines -----------------------------------------------------------------------------------------

function Lines({ env, characters, lines, clips, voices, pid }: { env: Env; characters: LibraryAsset[]; lines: VoiceLine[]; clips: AudioClip[]; voices: Voice[]; pid: string }) {
  const say = useToast();
  const [busy, setBusy] = useState(false);
  const seed = async () => {
    setBusy(true);
    try {
      const r = await api.post<VoiceLine[]>(`/projects/${pid}/voice-lines/seed`);
      say(r.length ? `${r.length} line${r.length === 1 ? "" : "s"} proposed from the breakdown.` : "No new spoken beats in the breakdown.");
      await env.load();
    } catch (e) {
      env.fail(e, "Could not seed lines.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div data-testid="lines">
      {env.canAudio && (
        <div className="row" style={{ marginBottom: 12 }}>
          <Button onClick={() => void seed()} busy={busy}>
            Propose lines from the breakdown
          </Button>
          <span className="small muted">Each spoken beat becomes a line with its speaker; edit before generating.</span>
        </div>
      )}
      {lines.length === 0 ? (
        <p className="hint">No lines yet.</p>
      ) : (
        <table className="lines-table">
          <thead>
            <tr>
              <th>Where</th>
              <th style={{ width: 150 }}>Speaker</th>
              <th>Line</th>
              <th style={{ width: 200 }}>Direction</th>
              <th style={{ width: 260 }}>Takes</th>
            </tr>
          </thead>
          <tbody>
            {lines.map((l, i) => (
              <LineRow
                key={l.id}
                no={i + 1}
                env={env}
                line={l}
                characters={characters}
                clips={clips.filter((c) => c.line_id === l.id)}
                hasVoice={voices.some((v) => v.character_asset_id === l.character_asset_id && v.state === "kept")}
              />
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function LineRow({ env, no, line, characters, clips, hasVoice }: { env: Env; no: number; line: VoiceLine; characters: LibraryAsset[]; clips: AudioClip[]; hasVoice: boolean }) {
  const [text, setText] = useState(line.text);
  const [direction, setDirection] = useState(line.direction);
  const [busy, setBusy] = useState(false);
  useEffect(() => setText(line.text), [line.text]);
  useEffect(() => setDirection(line.direction), [line.direction]);
  const save = async (patch: Record<string, unknown>) => {
    try {
      await api.patch(`/voice-lines/${line.id}`, patch);
      await env.load();
    } catch (e) {
      env.fail(e, "Could not save the line.");
    }
  };
  const where = [line.scene_key && `sc ${line.scene_key}`, line.beat_key].filter(Boolean).join(" · ") || "—";
  return (
    <tr data-testid="voice-line" data-beat={line.beat_key ?? ""}>
      <td className="where">{where}</td>
      <td>
        <select aria-label={`Speaker of line ${no}`} value={line.character_asset_id ?? ""} disabled={!env.canAudio} onChange={(e) => void save({ character_asset_id: e.target.value || null })}>
          <option value="">Not set</option>
          {characters.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </td>
      <td>
        <input aria-label={`Text of line ${no}`} value={text} readOnly={!env.canAudio} onChange={(e) => setText(e.target.value)} onBlur={() => text !== line.text && void save({ text })} />
      </td>
      <td>
        <input
          aria-label={`Direction of line ${no}`}
          value={direction}
          placeholder="softly, tired"
          readOnly={!env.canAudio}
          onChange={(e) => setDirection(e.target.value)}
          onBlur={() => direction !== line.direction && void save({ direction })}
        />
      </td>
      <td>
        {env.canRun && (
          <Button
            size="small"
            busy={busy}
            disabled={!hasVoice || !text.trim() || text !== line.text || direction !== line.direction}
            title={hasVoice ? undefined : "Keep a voice for the speaker first"}
            onClick={async () => {
              setBusy(true);
              await env.quoted(`/voice-lines/${line.id}/generate/quote`, {}, "Line");
              setBusy(false);
            }}
          >
            Generate
          </Button>
        )}
        {!hasVoice && line.character_asset_id && <div className="small muted">Keep {env.nameOf(line.character_asset_id)}&rsquo;s voice first.</div>}
        <ClipList env={env} clips={clips} label={`line ${no}`} />
      </td>
    </tr>
  );
}

// ---- music cues ------------------------------------------------------------------------------------

function Cues({ env, cues, clips, pid }: { env: Env; cues: MusicCue[]; clips: AudioClip[]; pid: string }) {
  if (cues.length === 0) return <p className="hint">No cues yet. Approve the music card with a cue sheet and its cues appear here.</p>;
  return (
    <div data-testid="cues">
      {cues.map((c) => (
        <CueCard key={c.key} env={env} cue={c} clips={clips.filter((x) => x.kind === "music" && x.cue_key === c.key)} pid={pid} />
      ))}
    </div>
  );
}

function CueCard({ env, cue, clips, pid }: { env: Env; cue: MusicCue; clips: AudioClip[]; pid: string }) {
  const [busy, setBusy] = useState(false);
  return (
    <section className="cue-card" aria-label={`Cue ${cue.cue}`} data-testid="cue">
      <h3 style={{ margin: 0 }}>{cue.cue}</h3>
      <div className="facts">
        <span>Scenes {cue.scenes || "—"}</span>
        <span data-testid="cue-seconds">{secs(cue.seconds)}</span>
        <span>{cue.bpm ? `${cue.bpm} bpm${cue.bpm_from ? ` (${cue.bpm_from.replace("_", " ")})` : ""}` : "no tempo"}</span>
      </div>
      {cue.prompt && <p className="small">{cue.prompt}</p>}
      {env.canRun && (
        <Button
          size="small"
          busy={busy}
          onClick={async () => {
            setBusy(true);
            await env.quoted(`/projects/${pid}/music-cues/${encodeURIComponent(cue.key)}/generate/quote`, {}, "Cue");
            setBusy(false);
          }}
        >
          Generate
        </Button>
      )}
      <ClipList env={env} clips={clips} label={`cue ${cue.cue}`} />
    </section>
  );
}

// ---- clips -----------------------------------------------------------------------------------------

function ClipList({ env, clips, label }: { env: Env; clips: AudioClip[]; label: string }) {
  if (!clips.length) return null;
  return (
    <ul className="clips" aria-label={`Takes of ${label}`}>
      {clips.map((c, i) => (
        <li key={c.id} data-testid="audio-clip" data-state={c.state}>
          <span>Take {i + 1}</span>
          {c.state === "ready" && c.media_id ? (
            <AudioPlayer mediaId={c.media_id} label={`${label} take ${i + 1}`} />
          ) : (
            <span className="small muted">{OPEN.has(c.state) ? "generating…" : c.state}</span>
          )}
          {c.duration_s !== null && <span className="small muted">{secs(c.duration_s)}</span>}
          {c.chosen ? (
            <Badge tone="stamp">chosen</Badge>
          ) : (
            env.canAudio &&
            c.state === "ready" && (
              <Button size="small" variant="quiet" onClick={() => void env.chooseClip(c)}>
                Choose
              </Button>
            )
          )}
          {env.team && c.state === "failed" && c.error && <span className="err small">{c.error}</span>}
          {env.team && c.model_id && (
            <span className="small muted" title={c.prompt_sent}>
              {c.model_id}
              {c.seed !== null && c.seed !== undefined ? ` · seed ${c.seed}` : ""}
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

function AudioPlayer({ mediaId, label }: { mediaId: string; label: string }) {
  const url = useMediaUrl(mediaId);
  const el = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);
  if (!url) return <span className="small muted">loading…</span>;
  return (
    <>
      <audio ref={el} src={url} preload="auto" aria-label={label} onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onEnded={() => setPlaying(false)} />
      <Button
        size="small"
        variant="quiet"
        aria-label={`${playing ? "Pause" : "Play"} ${label}`}
        onClick={() => {
          const a = el.current;
          if (!a) return;
          if (a.paused) void a.play().catch(() => undefined);
          else a.pause();
        }}
      >
        {playing ? "❚❚ Pause" : "▶ Play"}
      </Button>
    </>
  );
}
