// SPDX-License-Identifier: AGPL-3.0-or-later
// Studio platform preview. Same look as app.js (styles.css), wired to the mock backend
// (server/mock_serve.py). Sample data only: nothing here calls a model or spends money.
import { h, render } from "preact";
import { useState, useEffect, useRef } from "preact/hooks";
import htm from "htm";
import { fountain } from "./text.js";

const html = htm.bind(h);
const enc = encodeURIComponent;

async function api(path, body) {
  const opts = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const r = await fetch("/api" + path, opts);
  const d = await r.json().catch(() => ({ error: r.statusText }));
  if (!r.ok) throw new Error(d.error || r.statusText);
  return d;
}
function useApi(path, deps = []) {
  const [d, setD] = useState(null);
  const [n, setN] = useState(0);
  useEffect(() => { let live = true; api(path).then((x) => live && setD(x)).catch((e) => live && setD({ error: e.message })); return () => { live = false; }; }, [path, n, ...deps]);
  return [d, () => setN((k) => k + 1)];
}
function useRoute() {
  const parse = () => location.hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  const [r, setR] = useState(parse());
  useEffect(() => { const on = () => { setR(parse()); scrollTo(0, 0); }; addEventListener("hashchange", on); return () => removeEventListener("hashchange", on); }, []);
  return r;
}
const href = (...p) => "#/" + p.map(enc).join("/");
const img = (f) => `/api/media/${f}`;
const pct = (x) => x == null ? "—" : `${Math.round(x * 100)}%`;
const sc = (x) => x == null ? "—" : x.toFixed(2);
const money = (c) => c === 0 ? "free" : `$${c.toFixed(2)}`;
const tint = (c) => `var(--rev-${c || "white"})`;

let sayHook = () => {};
const say = (m) => sayHook(m);
function StatusLine() {
  const [m, setM] = useState(null);
  useEffect(() => { sayHook = setM; }, []);
  useEffect(() => { if (!m) return; const t = setTimeout(() => setM(null), 3200); return () => clearTimeout(t); }, [m]);
  return m ? html`<div class="statusline" role="status">${m}</div>` : null;
}

// ------------------------------------------------------------------ shell

const NAV = [["", "Desk"], ["library", "Prompt library"], ["models", "Models"], ["evals", "Evals & rubrics"], ["feedback", "Feedback"], ["traces", "Traces"], ["team", "Team"]];

function Slate({ section, onCopilot }) {
  return html`<header class="slate">
    <a class="home" href="#/" title="Desk">
      <svg viewBox="0 0 20 20" aria-hidden="true"><rect x="3.5" y="2" width="13" height="16" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M6.5 7h7M6.5 10h5M6.5 13h7" stroke="currentColor" stroke-width="1.6"/></svg>
      Studio
    </a>
    <nav class="rail" aria-label="Sections">
      ${NAV.map(([k, l]) => html`<a href=${"#/" + k} aria-current=${section === k ? "page" : undefined}>${l}</a>`)}
    </nav>
    <div class="spacer"></div>
    <div class="tools">
      <span class="preview-tag" title="Mock backend with sample data">Preview · sample data</span>
      <button class="btn copilot-btn" onClick=${onCopilot}><span class="spark"></span>Copilot</button>
    </div>
  </header>`;
}

function App() {
  const route = useRoute();
  const [open, setOpen] = useState(true);
  useEffect(() => { document.body.classList.toggle("with-copilot", open); }, [open]);
  const [s0, s1, s2, s3] = route;
  let screen, section = s0 || "", page = s0 || "desk";
  if (s0 === "p" && s1) { section = ""; page = s2 || "board"; screen = html`<${Project} key=${s1} pid=${s1} stage=${s2 || "board"} sub=${s3} />`; }
  else if (s0 === "library") screen = s1 ? html`<${PromptPage} id=${s1} />` : html`<${Library} />`;
  else if (s0 === "models") screen = html`<${Models} />`;
  else if (s0 === "evals") screen = html`<${Evals} />`;
  else if (s0 === "feedback") screen = html`<${Feedback} cid=${s1} />`;
  else if (s0 === "traces") screen = s1 ? html`<${Trace} id=${s1} />` : html`<${Traces} />`;
  else if (s0 === "team") screen = html`<${Team} />`;
  else screen = html`<${Desk} onAsk=${() => setOpen(true)} />`;
  return html`<${Slate} section=${section} onCopilot=${() => setOpen(!open)} />
    ${screen}
    ${open && html`<${Copilot} page=${page} where=${route.join(" / ") || "Desk"} onClose=${() => setOpen(false)} />`}
    <${StatusLine} />`;
}

// ------------------------------------------------------------------ copilot

const SUGGEST = {
  desk: ["What's next?", "How much have we spent?"], shots: ["Why was this rejected?"], brainstorm: ["Give me three more directions"],
  models: ["Which model for a close-up?"], library: ["What changed in v7?"], edit: ["Tighten the cut on 12C"], board: ["What's next?"],
};
function Copilot({ page, where, onClose }) {
  const [log, setLog] = useState([{ who: "ai", text: "I can see the page you're on. Ask me to explain, draft or change something — I'll show what I did and you can undo it.", actions: [] }]);
  const [text, setText] = useState("");
  const end = useRef(null);
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [log]);
  const send = async (t) => {
    if (!t.trim()) return;
    setLog((l) => [...l, { who: "you", text: t }]);
    setText("");
    const r = await api("/copilot", { page, text: t });
    setLog((l) => [...l, { who: "ai", ...r }]);
  };
  return html`<aside class="copilot" aria-label="Copilot">
    <header><b>Copilot</b><button class="btn quiet" onClick=${onClose} aria-label="Close copilot">✕</button></header>
    <div class="ctx">Looking at: ${where} · model: Sonnet via OpenRouter (your key)</div>
    <div class="log">
      ${log.map((m) => html`<div class=${"msg " + m.who}>${m.text}
        ${m.actions?.length > 0 && html`<div class="acts">${m.actions.map((a) => html`<a class="btn small" href=${a.href}>${a.label}</a>`)}</div>`}</div>`)}
      <div ref=${end}></div>
    </div>
    <div class="sugg">${(SUGGEST[page] || SUGGEST.desk).map((s) => html`<button onClick=${() => send(s)}>${s}</button>`)}</div>
    <form onSubmit=${(e) => { e.preventDefault(); send(text); }}>
      <input value=${text} onInput=${(e) => setText(e.target.value)} placeholder="Ask, or tell it what to change" aria-label="Message the copilot" />
      <button class="btn primary">Send</button>
    </form>
  </aside>`;
}

// ------------------------------------------------------------------ desk (home)

function Desk({ onAsk }) {
  const [d] = useApi("/home");
  if (!d) return html`<main></main>`;
  const stageLabel = { script: "Script", shots: "Shots", edit: "Edit" };
  return html`<main><div class="wide">
    <h1 class="big">Good morning, ${d.me.name}.</h1>
    <p class="lede2">${d.me.company} · ${d.me.org} · ${d.me.role}</p>
    <div class="two">
      <section>
        <div class="cols">
          ${d.projects.map((p) => html`<a class="folder" href=${href("p", p.id)}>
            <img src=${img(p.poster)} alt="" />
            <div class="fbody">
              <div class="t">${p.title}</div>
              <div class="l">${p.logline}</div>
              <div class="bar"><i style=${`width:${p.progress * 100}%`}></i></div>
              <div class="meta"><span>${stageLabel[p.stage]}</span><span>due ${new Date(p.due).toLocaleDateString(undefined, { day: "numeric", month: "short" })}</span></div>
              <div class="next">${p.next}</div>
            </div></a>`)}
        </div>
      </section>
      <section class="margin" style="position:static">
        <section><h4>Needs you</h4>
          <ul class="inbox">${d.inbox.map((x) => html`<li><a href=${x.link}><span class=${"k " + x.kind}></span><span>${x.text}</span><small>${x.project}</small></a></li>`)}</ul>
        </section>
        <section><h4>Start something</h4>
          <p class="hint">Describe it in a sentence. The copilot drafts loglines, a schedule and a crew list for you to edit.</p>
          <button class="btn primary" onClick=${onAsk}>New project with the copilot</button>
        </section>
      </section>
    </div>
  </div></main>`;
}

// ------------------------------------------------------------------ project

const STAGE_TABS = [["board", "Board"], ["brainstorm", "Brainstorm"], ["script", "Script"], ["breakdown", "Breakdown"], ["shots", "Shots"], ["edit", "Edit"], ["delivery", "Delivery"]];

function Project({ pid, stage, sub }) {
  const [p, reload] = useApi(`/projects/${enc(pid)}`);
  if (!p) return html`<main></main>`;
  if (p.error) return html`<main><p class="err">${p.error}</p></main>`;
  let body;
  if (stage === "board") body = html`<${Board} p=${p} reload=${reload} />`;
  else if (stage === "brainstorm") body = html`<${Brainstorm} p=${p} />`;
  else if (stage === "script") body = html`<${Script} p=${p} />`;
  else if (stage === "shots") body = html`<${Shots} p=${p} take=${sub} />`;
  else if (stage === "edit") body = html`<${Edit} p=${p} />`;
  else body = html`<div class="wide"><div class="page"><div class="blank"><p>${stage === "breakdown" ? "The stripboard from today's app lives here unchanged." : "Delivery: render masters, captions, loudness check and a review link for the client."}</p></div></div></div>`;
  return html`<div class="subrail">
      <div class="film-title">${p.title}</div>
      <nav class="rail" aria-label="Process">${STAGE_TABS.map(([k, l]) => html`<a href=${href("p", pid, k)} aria-current=${stage === k ? "page" : undefined}>${l}
        ${{ brainstorm: "✓", script: "✓", breakdown: "✓" }[k] && pid === "the-count" ? html`<span class="tick">✓</span>` : null}
        ${k === "shots" && pid === "the-count" ? html`<span class="flagdot" title="Takes to review"></span>` : null}</a>`)}</nav>
    </div>
    <main>${body}</main>`;
}

function Board({ p, reload }) {
  const cols = [["todo", "To do"], ["doing", "In progress"], ["review", "In review"], ["done", "Done"]];
  const move = async (t, dir) => {
    const i = cols.findIndex(([k]) => k === t.col);
    const next = cols[Math.max(0, Math.min(cols.length - 1, i + dir))][0];
    await api(`/projects/${enc(p.id)}/tasks`, { id: t.id, col: next });
    reload();
  };
  return html`<div class="wide">
    <h2 class="sec">Board</h2>
    <p class="lede2">Every task belongs to a stage and a role. Move a card when it changes hands; the copilot reads this board when you ask “what's next?”.</p>
    <div class="kanban">${cols.map(([k, l]) => {
      const ts = p.tasks.filter((t) => t.col === k);
      return html`<div class="kcol"><h4>${l}<span>${ts.length}</span></h4>
        ${ts.map((t) => html`<div class="kcard"><b>${t.title}</b>
          <div class="row"><span><span class="av">${t.who}</span> ${t.role}</span><span class="pill">${t.stage}</span></div>
          <div class="row" style="margin-top:8px">
            <button class="btn small quiet" onClick=${() => move(t, -1)} disabled=${k === "todo"}>← back</button>
            <button class="btn small quiet" onClick=${() => move(t, 1)} disabled=${k === "done"}>forward →</button></div>
        </div>`)}</div>`;
    })}</div>
  </div>`;
}

function Brainstorm({ p }) {
  return html`<div class="wide">
    <h2 class="sec">Brainstorm</h2>
    <p class="lede2">Index cards from the team and the copilot (yellow). Vote, keep or cut. Kept cards feed the premise.</p>
    <div class="cards">${p.ideas.map((i) => html`<div class=${"icard" + (i.by === "Copilot" ? " ai" : "") + (i.kept ? "" : " cut")}>
      <p>${i.text}</p><div class="row"><span>${i.by}</span><span>▲ ${i.votes}</span></div></div>`)}</div>
  </div>`;
}

function Script({ p }) {
  return html`<div class="desk no-left">
    <article class="page tint" style="--tint: var(--rev-blue)">
      <div class="page-head"><span><b>Script</b> · revision 3 · blue pages</span><span>Approved by Daniel Ortiz</span></div>
      <div class="stamp-mark">APPROVED<small>D. Ortiz · 2 Dec</small></div>
      <div class="screenplay" dangerouslySetInnerHTML=${{ __html: fountain(p.script).html }}></div>
    </article>
    <aside class="margin">
      <section><h4>Script rubric v2</h4><p class="hint">Judge: Opus · pass mark 0.70</p>
        <ul class="checks"><li>✓ Every scene changes something</li><li>✓ Hook in the first 10 seconds</li><li>✓ No culture inferred from names</li></ul></section>
      <section><h4>Prompt used</h4><p class="hint"><a href="#/library/premise.loglines">Premise — five loglines v4</a> → Script draft v9</p></section>
    </aside>
  </div>`;
}

function Shots({ p, take }) {
  if (take) return html`<${Take} p=${p} id=${take} />`;
  return html`<div class="wide">
    <h2 class="sec">Shots</h2>
    <p class="lede2">Each shot keeps every take. Blue ring: approved. Yellow: waiting for you.</p>
    <div class="sheet">${p.shots.map((s) => html`<figure class=${"frame" + (s.status === "review" ? " proposed" : "")}>
      <a class="shot" href=${href("p", p.id, "shots", s.takes[s.takes.length - 1])}><img src=${img(s.still)} alt="" /><span class="edge-num">${s.id}  ${s.takes.length} TAKE${s.takes.length > 1 ? "S" : ""}</span></a>
      <figcaption><b>${s.id} · ${s.desc}</b>${s.status === "approved" ? "Approved" : s.status === "review" ? "Waiting for review" : "Draft"}</figcaption></figure>`)}</div>
  </div>`;
}

const REASONS = ["Looks at the lens", "Wrong outfit", "Duplicate props", "Face morph", "Wrong scale", "Other"];
function Take({ p, id }) {
  const [t, reload] = useApi(`/takes/${enc(id)}`);
  const [reason, setReason] = useState(null);
  const [note, setNote] = useState("");
  if (!t) return null;
  const shot = p.shots.find((s) => s.id === t.shot);
  const verdict = async (v) => {
    await api(`/takes/${enc(id)}/verdict`, { verdict: v, reason, note });
    say(v === "approved" ? "Approved — the model's team rating goes up." : "Flagged. It is now in Feedback with its full lineage.");
    reload();
  };
  const added = t.enhanced.startsWith(t.original.replace(/\.$/, "")) ? null : t.enhanced;
  return html`<div class="wide"><div class="take-grid">
    <div>
      <div class="take-img"><img src=${img(t.still)} alt="" /><span class="edge-num">${t.shot} · TAKE ${t.v} · ${t.model.toUpperCase()}</span></div>
      <div class="takes-strip">${shot.takes.map((k, i) => html`<button aria-current=${k === id ? "true" : undefined} onClick=${() => (location.hash = href("p", p.id, "shots", k))}>
        <img src=${img(["12c.jpg", "10a.jpg", "13e.jpg"][i] || shot.still)} alt="" />Take ${i + 1}</button>`)}</div>
      <div class="page" style="min-height:0;padding:28px 32px;margin-top:22px">
        ${t.verdict ? html`<p><span class=${"pill " + (t.verdict === "approved" ? "live" : "bad")}>${t.verdict}</span> ${t.reason ? `· “${t.reason}”` : ""} ${t.note ? `· ${t.note}` : ""}</p>`
          : html`<div class="row"><button class="btn stamp" onClick=${() => verdict("approved")}>Approve</button>
              <span class="muted small">or say what's wrong:</span></div>
            <div class="reasons">${REASONS.map((r) => html`<button aria-pressed=${reason === r} onClick=${() => setReason(r)}>${r}</button>`)}</div>
            <textarea class="note" placeholder="What should it have been? (optional)" value=${note} onInput=${(e) => setNote(e.target.value)}></textarea>
            <div class="row" style="margin-top:8px"><button class="btn" disabled=${!reason} onClick=${() => verdict("rejected")}>Reject and flag</button>
              <button class="btn quiet">Edit instead of re-render</button></div>`}
      </div>
    </div>
    <aside class="margin" style="position:static">
      <section><h4>Lineage</h4>
        <dl class="lineage">
          <dt>Original prompt</dt><dd>${t.original}</dd>
          <dt>Enhanced prompt</dt><dd>${t.enhanced}</dd>
          <dt>Prompt template</dt><dd><a href=${href("library", t.prompt)}>${t.prompt} v${t.prompt_v}</a></dd>
          <dt>Quick tags</dt><dd>${t.tags.join(" · ")}</dd>
          <dt>Model</dt><dd>${t.model} · seed ${t.seed} · ${money(t.cost)} · ${t.secs}s</dd>
          <dt>AI judge (${t.judge.rubric})</dt><dd>${sc(t.judge.score)} — ${t.judge.notes}</dd>
        </dl>
        <p style="margin-top:14px"><a class="btn small" href=${href("traces", t.trace)}>Open the full trace</a></p>
      </section>
      <section><h4>Model pick for this shot</h4><p class="hint">“Character close-up, photoreal” → nano-banana-2.1, team approval 79%.</p><a class="btn small quiet" href="#/models">Why this model?</a></section>
    </aside>
  </div></div>`;
}

function Edit({ p }) {
  const [sel, setSel] = useState(0);
  const total = p.cut.reduce((a, c) => a + c.dur, 0);
  const shot = (id) => p.shots.find((s) => s.id === id) || {};
  return html`<div class="wide">
    <h2 class="sec">Edit</h2>
    <p class="lede2">Approved takes arrive here already in script order. Trim by hand, or ask the copilot (“tighten 12C”, “move the VO earlier”). Rendering runs on the server.</p>
    <div class="page" style="padding:24px">
      <div class="viewer"><img src=${img(shot(p.cut[sel]?.shot).still)} alt="" /><span class="tc">${p.cut[sel]?.shot} · 00:00:${String(Math.round(p.cut.slice(0, sel).reduce((a, c) => a + c.dur, 0))).padStart(2, "0")}:00</span></div>
      <div class="tl">
        <div class="track">${p.cut.map((c, i) => html`<div class="clip" style=${`flex:${c.dur}`} onClick=${() => setSel(i)}><img src=${img(shot(c.shot).still)} alt="" /><span>${c.shot} ${c.dur}s</span></div>`)}</div>
        <div class="track audio"><div class="clip vo" style="flex:6"><span>VO · Nell take 2</span></div><div class="clip vo" style="flex:4"><span>VO · Foreman</span></div><div style=${`flex:${Math.max(1, total - 10)}`}></div></div>
        <div class="track audio"><div class="clip" style=${`flex:${total}`}><span>Music · “The count” sketch</span></div></div>
      </div>
      <p class="powered">Timeline and render powered by HyperFrames (Apache-2.0). Running length ${total.toFixed(1)}s.</p>
    </div>
  </div>`;
}

// ------------------------------------------------------------------ prompt library

function Library() {
  const [d] = useApi("/library");
  const [f, setF] = useState("all");
  if (!d) return html`<main></main>`;
  const list = d.prompts.filter((p) => f === "all" || p.scenario === f);
  const scen = (id) => d.scenarios.find((s) => s.id === id)?.label;
  return html`<main><div class="wide">
    <h1 class="big">Prompt library</h1>
    <p class="lede2">Prompts that worked, sorted by scenario and the models they were tested on. Every version says which feedback created it and how it scored, so a mistake fixed once stays fixed.</p>
    <div class="filters"><button aria-pressed=${f === "all"} onClick=${() => setF("all")}>All</button>
      ${d.scenarios.map((s) => html`<button aria-pressed=${f === s.id} onClick=${() => setF(s.id)}>${s.label}</button>`)}</div>
    <ul class="plist">${list.map((p) => {
      const live = p.versions.find((v) => v.status === "live");
      const cand = p.versions.find((v) => v.status === "candidate");
      return html`<li><a href=${href("library", p.id)}>
        <b>${p.title}</b><span><span class="pill live">v${p.live} live</span> ${cand && html`<span class="pill cand">v${cand.v} to test</span>`}</span>
        <span class="muted small">${scen(p.scenario)} · ${p.models.join(", ")} · used ${p.uses}×</span><span class="muted small">approval ${pct(live?.approval)}</span>
      </a></li>`;
    })}</ul>
  </div></main>`;
}

function PromptPage({ id }) {
  const [p, reload] = useApi(`/library/${enc(id)}`);
  const [sel, setSel] = useState(null);
  if (!p) return html`<main></main>`;
  const vs = p.versions;
  const v = vs.find((x) => x.v === sel) || vs.find((x) => x.status === "candidate") || vs.find((x) => x.status === "live");
  const prev = vs[vs.indexOf(v) - 1];
  const promote = async () => { await api(`/library/${enc(id)}/promote`, { v: v.v }); say(`v${v.v} is live. v${prev?.v ?? ""} kept for rollback.`); reload(); };
  const runEval = async () => { const r = await api("/evals/run", { prompt: id, v: v.v }); say(`Eval ${r.id}: ${sc(r.score)} vs ${sc(r.base)} — passed.`); location.hash = "#/evals"; };
  return html`<main><div class="desk">
    <aside class="stack"><h4>Versions</h4><ol>
      ${vs.map((x) => html`<li><button aria-current=${x === v ? "true" : undefined} onClick=${() => setSel(x.v)} style=${`--tint:${tint(x.colour)}`}>
        <span class="edge"></span><span class="v">v${x.v}${x.status === "live" && html`<span class="ok">live</span>`}${x.status === "candidate" && html`<span class="ok" style="color:var(--flag-ink);background:var(--flag);padding:0 4px">test</span>`}</span>
        <span class="meta">${x.date} · ${x.score == null ? "not evaluated" : "score " + sc(x.score)}</span></button></li>`)}
    </ol></aside>
    <article class="page" style="min-height:0">
      <div class="page-head"><span><b>${p.title}</b> · v${v.v}</span><span>${p.owner}</span></div>
      <div class="vpage" style=${`--tint:${tint(v.colour)}`}>
        <p class="why">${v.why}</p>
        <pre>${v.text}</pre>
        ${prev && html`<p class="small muted">Changed from v${prev.v}: <span class="mono">${prev.text}</span></p>`}
      </div>
      <div class="nums">
        <div><b>${sc(v.score)}</b><span>rubric score</span></div><div><b>${pct(v.approval)}</b><span>human approval</span></div>
        <div><b>${p.uses}</b><span>uses</span></div><div><b>${p.models.length}</b><span>models tested</span></div>
      </div>
      <div class="row">
        ${v.status === "candidate" && html`<button class="btn primary" onClick=${runEval}>Run eval on 40 saved cases</button>`}
        ${v.status !== "live" && v.score != null && html`<button class="btn stamp" onClick=${promote}>Make v${v.v} live</button>`}
        ${v.status === "live" && html`<span class="muted small">Live in Film pipeline v4 · Cards → Images step</span>`}
      </div>
    </article>
    <aside class="margin">
      <section><h4>Works with</h4><p class="hint">${p.models.join(" · ")}</p></section>
      <section><h4>Variables</h4><p class="hint mono">${[...new Set((v.text.match(/\{[a-z_:]+\}/g) || []))].join("  ")}</p></section>
      <section><h4>Rule</h4><p class="hint">A version goes live only after it beats the live one on the eval set and a person approves it.</p></section>
    </aside>
  </div></main>`;
}

// ------------------------------------------------------------------ models

function Models() {
  const [d] = useApi("/models");
  const [s, setS] = useState("char-closeup");
  if (!d) return html`<main></main>`;
  const rows = d.rankings[s] || [];
  const w = (n) => Math.max(0.3, 1 - n / 150);
  return html`<main><div class="wide">
    <h1 class="big">Model picks</h1>
    <p class="lede2">For each kind of shot, the suggested model. It starts from public benchmarks; as your team approves and rejects takes, their ratings take over.</p>
    <div class="filters">${d.scenarios.map((x) => html`<button aria-pressed=${s === x.id} onClick=${() => setS(x.id)}>${x.label}</button>`)}</div>
    <div class="page" style="min-height:0;padding:28px 32px">
      <table class="rank"><thead><tr><th>Model</th><th>Benchmark</th><th>Team rating</th><th>Score</th><th>Approved</th><th>Cost / take</th><th>Why</th></tr></thead>
      <tbody>${rows.map((r) => {
        const score = r.bench * w(r.votes) + r.team * (1 - w(r.votes));
        return html`<tr class=${r.pick ? "pick" : ""}>
          <td><b>${r.model}</b>${r.pick && html`<div class="small" style="color:var(--stamp)">Suggested</div>`}${r.local && html`<div class="small muted">dev box</div>`}</td>
          <td><span class="meter"><i style=${`width:${r.bench * 100}%`}></i></span>${sc(r.bench)}</td>
          <td><span class="meter t"><i style=${`width:${r.team * 100}%`}></i></span>${sc(r.team)}<div class="small muted">${r.votes} votes</div></td>
          <td class="mono"><b>${sc(score)}</b></td><td>${pct(r.approval)}</td><td>${money(r.cost)}<div class="small muted">${r.secs}s</div></td>
          <td class="small">${r.why}</td></tr>`;
      })}</tbody></table>
      <div class="formula">${d.formula}</div>
    </div>
  </div></main>`;
}

// ------------------------------------------------------------------ evals

function Evals() {
  const [d] = useApi("/evals");
  if (!d) return html`<main></main>`;
  return html`<main><div class="wide">
    <h1 class="big">Evals & rubrics</h1>
    <p class="lede2">Rubrics say what “good” means. Evals replay saved cases against a new prompt or model before anything goes live. Agreement shows how often the AI judge matches your people.</p>
    <div class="two">
      <section>
        <h2 class="sec" style="font-size:22px;margin-bottom:12px">Runs</h2>
        ${d.runs.map((r) => html`<div class="page" style="min-height:0;padding:22px 26px;margin-bottom:18px">
          <div class="page-head" style="margin:-6px 0 12px"><span><b>${r.id}</b> · <a href=${href("library", r.prompt)}>${r.prompt}</a> v${r.v} vs v${r.vs}</span>
            <span class=${"pill " + (r.status === "passed" ? "live" : "bad")}>${r.status}</span></div>
          <div class="nums"><div><b>${sc(r.score)}</b><span>new (was ${sc(r.base)})</span></div><div><b>${r.pass}/${r.cases}</b><span>cases passed</span></div>
            <div><b>${pct(r.agreement)}</b><span>judge = human</span></div><div><b>$${r.cost.toFixed(2)}</b><span>eval cost</span></div></div>
          ${r.by_criterion.length > 0 && html`<div class="bars">${r.by_criterion.map(([n, nv, ov]) => html`<div class="b"><span>${n}</span>
            <div class="m"><i style=${`width:${ov * 100}%`}></i></div><div class="m new"><i style=${`width:${nv * 100}%`}></i></div></div>`)}
            <p class="small muted">Grey: live version. Blue: new version.</p></div>`}
          ${r.note && html`<p class="small" style="color:var(--error)">${r.note}</p>`}
        </div>`)}
      </section>
      <section>
        <h2 class="sec" style="font-size:22px;margin-bottom:12px">Rubrics</h2>
        ${d.rubrics.map((rb) => html`<div class="page" style="min-height:0;padding:20px 22px;margin-bottom:18px">
          <b>${rb.title}</b> <span class="muted small">v${rb.version} · ${rb.applies} · pass ${rb.pass}</span>
          <ul class="crit">${rb.criteria.map((c) => html`<li><span>${c.name} ${c.new && html`<span class="pill cand">new</span>`}<br /><small>${c.how}</small></span><span class="w">${Math.round(c.weight * 100)}%</span></li>`)}</ul>
          <p class="small muted">Judge agrees with people ${pct(rb.agreement)} of the time.</p>
        </div>`)}
      </section>
    </div>
  </div></main>`;
}

// ------------------------------------------------------------------ feedback

function Feedback({ cid }) {
  const [d, reload] = useApi("/feedback");
  if (!d) return html`<main></main>`;
  const c = d.clusters.find((x) => x.id === cid);
  if (c) {
    const make = async () => { const r = await api("/feedback/candidate", { cluster: c.id }); say(`Candidate ${r.prompt} v${r.v} created.`); location.hash = href("library", r.prompt); };
    const flags = d.flags.filter((f) => f.cluster === c.id);
    return html`<main><div class="wide"><div class="page" style="min-height:0">
      <div class="page-head"><span><a href="#/feedback">Feedback</a> / <b>${c.label}</b></span><span>${c.count} of ${c.of} rejections this week</span></div>
      <div class="steps">
        <div class="done"><b>Flagged</b><br />${c.count} takes</div>
        <div class=${c.proposes ? "done" : ""}><b>Fix suggested</b><br />by the copilot</div>
        <div class=${c.status === "candidate created" ? "done" : c.proposes ? "now" : ""}><b>Candidate prompt</b><br />new version</div>
        <div><b>Eval</b><br />beats live?</div><div><b>Live</b><br />after sign-off</div>
      </div>
      <div class="thumbs">${c.examples.map((e) => html`<img src=${img(e)} alt="" />`)}</div>
      <div class="suggest"><h4>Copilot suggestion</h4><p class="why" style="margin:0">${c.suggestion}</p></div>
      ${c.proposes && html`<div class="vpage" style=${`--tint:${tint(c.proposes.colour)}`}><b>Proposed ${c.prompt} v${c.proposes.v}</b><pre>${c.proposes.text}</pre></div>`}
      ${c.proposes && c.status !== "candidate created" && html`<button class="btn primary" onClick=${make}>Create candidate v${c.proposes.v} and test it</button>`}
      ${c.status === "candidate created" && html`<a class="btn" href=${href("library", c.prompt)}>Open candidate in the library</a>`}
      <h4 style="margin-top:28px">Flags</h4>
      <ul class="notes">${flags.map((f) => html`<li>${f.note || f.reason}<small>${f.who} · ${f.at.replace("T", " ").slice(0, 16)} · take <a href=${href("p", "the-count", "shots", f.take)}>${f.take}</a></small></li>`)}</ul>
    </div></div></main>`;
  }
  return html`<main><div class="wide">
    <h1 class="big">Feedback</h1>
    <p class="lede2">Every rejected take, grouped by why. Each group links to the prompts, tags, models and traces behind it, and the copilot suggests how to fix the workflow.</p>
    <div class="page" style="min-height:0;padding:20px 32px">
      ${d.clusters.map((c) => html`<a class="cluster" href=${href("feedback", c.id)}>
        <span><b>${c.label}</b><br /><span class="small muted">${c.prompt} · ${c.status}</span></span><span class="n">${c.count}</span></a>`)}
    </div>
  </div></main>`;
}

// ------------------------------------------------------------------ traces

function Traces() {
  const [d] = useApi("/traces");
  if (!d) return html`<main></main>`;
  return html`<main><div class="wide">
    <h1 class="big">Traces</h1>
    <p class="lede2">Every run, step by step: which prompt version, which model, what went in and out, what it cost, what the judge and the people said.</p>
    <div class="page" style="min-height:0;padding:20px 32px"><ul class="plist">
      ${d.traces.map((t) => html`<li><a href=${href("traces", t.id)}><b>${t.title}</b><span class="mono">${t.secs}s · $${t.cost.toFixed(2)}</span>
        <span class="small muted">${t.project} · ${t.workflow} · ${t.at.replace("T", " ").slice(0, 16)}</span><span class="small">${t.status}</span></a></li>`)}
    </ul></div>
  </div></main>`;
}

function Trace({ id }) {
  const [t] = useApi(`/traces/${enc(id)}`);
  const [sel, setSel] = useState(null);
  if (!t) return html`<main></main>`;
  const s = t.spans.find((x) => x.id === sel) || t.spans.find((x) => x.flag) || t.spans[0];
  return html`<main><div class="wide"><div class="two">
    <div class="page" style="min-height:0;padding:28px 32px">
      <div class="page-head"><span><a href="#/traces">Traces</a> / <b>${t.title}</b></span><span>${t.workflow} · ${t.secs}s · $${t.cost.toFixed(2)}</span></div>
      <div class="wf">${t.spans.map((x) => html`<button aria-current=${x === s ? "true" : undefined} onClick=${() => setSel(x.id)}>
        <span class="nm" style=${`padding-left:${x.depth * 18}px`}>${x.flag ? "⚑ " : ""}${x.name}</span>
        <span class="lane"><i class=${x.kind + (x.flag ? " flagged" : "")} style=${`left:${(x.start / t.secs) * 100}%;width:${Math.max(0.8, (x.dur / t.secs) * 100)}%`}></i></span>
        <span class="d">${x.dur}s</span></button>`)}</div>
      <p class="small muted" style="margin-top:12px">Blue: LLM · gold: generation · green: AI judge · black: person. ⚑ marks where it went wrong.</p>
    </div>
    <aside class="page spanbox" style="min-height:0;padding:24px">
      <h4 style="margin:0 0 12px">${s.name}</h4>
      ${s.flag && html`<p><span class="flagnote">${s.flag}</span></p>`}
      <dl>
        ${s.model && html`<dt>Model</dt><dd>${s.model}</dd>`}
        ${s.prompt && html`<dt>Prompt</dt><dd><a href=${href("library", s.prompt.split(" ")[0])}>${s.prompt}</a></dd>`}
        ${s.tokens && html`<dt>Tokens</dt><dd>${s.tokens}</dd>`}
        ${s.cost != null && html`<dt>Cost</dt><dd>$${s.cost.toFixed(3)}</dd>`}
        ${s.refs && html`<dt>Inputs</dt><dd>${s.refs}</dd>`}
        ${s.input && html`<dt>In</dt><dd><pre>${s.input}</pre></dd>`}
        ${s.output && html`<dt>Out</dt><dd><pre>${s.output}</pre></dd>`}
      </dl>
      <div class="row" style="margin-top:16px">
        <button class="btn small" onClick=${() => say("Preview: would replay this step with the live prompt (no spend without your yes).")}>Replay this step</button>
        <button class="btn small quiet" onClick=${() => say("Copied the span as JSON.")}>Copy as JSON</button></div>
    </aside>
  </div></div></main>`;
}

// ------------------------------------------------------------------ team

function Team() {
  const [d] = useApi("/team");
  if (!d) return html`<main></main>`;
  return html`<main><div class="wide"><div class="two">
    <div class="page" style="min-height:0;padding:28px 32px">
      <div class="page-head"><span><b>Features</b> · members</span><button class="btn small primary">Invite</button></div>
      <table class="rank"><thead><tr><th></th><th>Name</th><th>Stage</th><th>Role</th></tr></thead>
        <tbody>${d.members.map((m) => html`<tr><td><span class="av">${m.i}</span></td><td>${m.name}</td><td>${m.stage}</td><td>${m.role}</td></tr>`)}</tbody></table>
    </div>
    <aside class="margin" style="position:static">
      <section><h4>Organisations</h4><ul class="notes">${d.orgs.map((o) => html`<li>${o.name}<small>${o.members} members</small></li>`)}</ul></section>
      <section><h4>Admins control</h4><p class="hint">Workflows and their templates · custom prompts · which model each step uses · projects · the monthly generation budget.</p></section>
    </aside>
  </div></div></main>`;
}

render(html`<${App} />`, document.getElementById("app"));
