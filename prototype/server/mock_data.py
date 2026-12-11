# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sample data for the platform preview. Every number here is made up for the mock — none is a
real benchmark, price or rating. The stills are real frames from THE COUNT."""

ME = {"name": "Maya", "role": "Organisation admin", "org": "Features", "company": "Northlight Pictures"}

PROJECTS = [
    {"id": "the-count", "title": "THE COUNT", "logline": "1998, a West Virginia mine collapse. A widow counts the tags on the rescue board.",
     "stage": "shots", "progress": 0.62, "due": "2026-12-19", "poster": "07a.jpg", "team": ["MC", "DO", "IB", "SW", "HV"],
     "next": "12 takes waiting for review"},
    {"id": "metro-bartide", "title": "METRO BARTIDE", "logline": "Three flatmates, one shared umbrella, a monsoon of excuses.",
     "stage": "script", "progress": 0.28, "due": "2027-01-10", "poster": "01a.jpg", "team": ["MC", "HV"],
     "next": "Script v3 needs Director sign-off"},
    {"id": "one-more-chai", "title": "ONE MORE CHAI", "logline": "Two old friends argue about a memory neither of them trusts.",
     "stage": "edit", "progress": 0.84, "due": "2026-12-08", "poster": "03a.jpg", "team": ["DO", "SW"],
     "next": "Picture lock on Monday"},
]

PROCESS = [
    {"key": "brainstorm", "label": "Brainstorm"}, {"key": "script", "label": "Script", "gate": "A"},
    {"key": "breakdown", "label": "Breakdown", "gate": "B"}, {"key": "shots", "label": "Shots", "gate": "C"},
    {"key": "edit", "label": "Edit", "gate": "D"}, {"key": "delivery", "label": "Delivery"},
]

TASKS = [
    {"id": "t1", "title": "Lock Nell's identity plate", "who": "IB", "role": "Generator", "col": "done", "stage": "Pre-production"},
    {"id": "t2", "title": "Scene 7 shot list (tunnel crawl)", "who": "DO", "role": "Director", "col": "done", "stage": "Breakdown"},
    {"id": "t3", "title": "Review 12 takes for scenes 10–13", "who": "HV", "role": "Reviewer", "col": "review", "stage": "Shots"},
    {"id": "t4", "title": "Shot 12B: re-do gaze toward the lamp", "who": "IB", "role": "Generator", "col": "doing", "stage": "Shots"},
    {"id": "t5", "title": "Rescue-board VO, take 2", "who": "SW", "role": "Editor", "col": "doing", "stage": "Sound"},
    {"id": "t6", "title": "Rough cut, reels 1–2", "who": "SW", "role": "Editor", "col": "todo", "stage": "Edit"},
    {"id": "t7", "title": "Music brief for the final count", "who": "MC", "role": "Writer", "col": "todo", "stage": "Post"},
]

IDEAS = [
    {"id": "i1", "text": "The count is the whole film: every scene changes the number on the board.", "by": "Copilot", "votes": 4, "kept": True},
    {"id": "i2", "text": "Open on the tag board, empty hooks, and never show the collapse.", "by": "Maya Chen", "votes": 5, "kept": True},
    {"id": "i3", "text": "Danny tells it, twenty years later, at the same board.", "by": "Copilot", "votes": 2, "kept": False},
    {"id": "i4", "text": "Nell goes down herself — the one thing the town says she can't do.", "by": "Daniel Ortiz", "votes": 6, "kept": True},
]

SCRIPT = """INT. NELL'S KITCHEN - DAWN

Rain on the window. NELL (40s) sits at the table with a pencil and a hand-drawn map of the mine.

She counts tunnels under her breath.

NELL
Four-twelve. He said four-twelve.

EXT. MINE YARD - NIGHT

Floodlights. A crowd under umbrellas. The rescue board: forty brass tags, twelve hooks empty.

FOREMAN
We go when the air's right. Not before.

Nell steps past the tape.
"""

SHOTS = [
    {"id": "10A", "desc": "Tag board, empty hooks", "takes": ["tk-10a-1"], "status": "approved", "still": "05c.jpg"},
    {"id": "11B", "desc": "Nell in the tunnel mouth", "takes": ["tk-11b-1", "tk-11b-2"], "status": "approved", "still": "11b.jpg"},
    {"id": "12B", "desc": "Close: Nell by the lamp", "takes": ["tk-12b-1", "tk-12b-2", "tk-12b-3"], "status": "review", "still": "13e.jpg"},
    {"id": "12C", "desc": "Lamp on wet coal, glove", "takes": ["tk-12c-1"], "status": "review", "still": "10a.jpg"},
    {"id": "13A", "desc": "412 J+N scratched in rock", "takes": ["tk-13a-1"], "status": "approved", "still": "12c.jpg"},
    {"id": "13E", "desc": "Crawl toward the light", "takes": ["tk-13e-1"], "status": "draft", "still": "07f.jpg"},
]

CUT = [{"shot": "10A", "dur": 3.2}, {"shot": "11B", "dur": 4.0}, {"shot": "12B", "dur": 2.6},
       {"shot": "12C", "dur": 2.1}, {"shot": "13A", "dur": 3.4}, {"shot": "13E", "dur": 5.0}]


def take(id_, shot, still, v, verdict, model, prompt_v, tags, orig, enhanced, trace):
    return {"id": id_, "shot": shot, "still": still, "v": v, "verdict": verdict, "model": model, "seed": 41800 + v,
            "prompt": "keyframe.closeup", "prompt_v": prompt_v, "tags": tags, "original": orig, "enhanced": enhanced,
            "judge": {"score": 0.62 if verdict == "rejected" else 0.86, "rubric": "keyframe-v4",
                      "notes": "gaze target not named; eyes read toward camera" if verdict == "rejected" else "passes all criteria"},
            "cost": 0.04, "secs": 21, "trace": trace, "reason": None, "note": None}


TAKES = [
    take("tk-12b-1", "12B", "12c.jpg", 1, "rejected", "nano-banana-2.1", 6, ["50mm", "Static", "Lamp-lit tungsten", "character:Nell"],
         "Nell close-up by the lamp, looking ahead.",
         "Close-up of Nell, 50mm, lit only by the brass lamp at frame left, warm falloff, looking ahead.", "tr-7781"),
    take("tk-12b-2", "12B", "10a.jpg", 2, "rejected", "nano-banana-2.1", 6, ["50mm", "Static", "Lamp-lit tungsten", "character:Nell"],
         "Nell close-up by the lamp, looking ahead.",
         "Close-up of Nell, 50mm, lit only by the brass lamp at frame left, warm falloff, coal dust on her cheek, looking ahead.", "tr-7790"),
    take("tk-12b-3", "12B", "13e.jpg", 3, None, "nano-banana-2.1", 7, ["50mm", "Static", "Lamp-lit tungsten", "character:Nell"],
         "Nell close-up by the lamp, looking ahead.",
         "Close-up of Nell, 50mm, lit only by the brass lamp at frame left. She looks down at the lamp flame, not at the camera.", "tr-7802"),
    take("tk-12c-1", "12C", "10a.jpg", 1, None, "gpt-image-2.5-sunburst", 3, ["85mm", "Static", "Lamp-lit tungsten", "prop:lamp"],
         "Glove sets the lamp on wet coal.", "Insert, 85mm: a work glove sets a brass miner's lamp on wet coal; one lamp only.", "tr-7810"),
]
for sid, still in [("10A", "05c.jpg"), ("11B", "11b.jpg"), ("13A", "12c.jpg"), ("13E", "07f.jpg")]:
    TAKES.append(take(f"tk-{sid.lower()}-1", sid, still, 1, "approved", "nano-banana-2.1", 6, ["35mm"], "—", "—", "tr-7700"))
TAKES.append(take("tk-11b-2", "11B", "07a.jpg", 2, "approved", "nano-banana-2.1", 6, ["24mm", "Dolly in"], "—", "—", "tr-7701"))

SCENARIOS = [
    {"id": "char-closeup", "label": "Character close-up, photoreal", "kind": "image"},
    {"id": "establishing", "label": "Establishing wide, weather", "kind": "image"},
    {"id": "insert-prop", "label": "Insert / prop close-up", "kind": "image"},
    {"id": "dialogue-lipsync", "label": "Dialogue with lip sync", "kind": "video"},
    {"id": "motion-action", "label": "Action and body motion", "kind": "video"},
    {"id": "logline", "label": "Loglines and premise", "kind": "text"},
]

PROMPTS = [
    {"id": "keyframe.closeup", "title": "Keyframe — character close-up", "scenario": "char-closeup", "models": ["nano-banana-2.1", "gpt-image-2.5-sunburst"],
     "live": 7, "uses": 412, "owner": "Ifeoma Bello",
     "versions": [
         {"v": 5, "status": "retired", "colour": "blue", "date": "2026-10-02", "score": 0.71, "approval": 0.58, "why": "Added reference-picture wording.",
          "text": "Close-up of {character}, {lens}. {look}. Match the reference pictures exactly."},
         {"v": 6, "status": "retired", "colour": "pink", "date": "2026-11-03", "score": 0.77, "approval": 0.64, "why": "From 9 flags: “outfit invented”. Removed outfit description.",
          "text": "Close-up of {character}, {lens}. {look}. Outfit exactly as in the pictures; do not describe clothing."},
         {"v": 7, "status": "live", "colour": "yellow", "date": "2026-11-28", "score": 0.84, "approval": 0.79, "why": "From 14 flags: “looks at the lens”. Name the gaze target.",
          "text": "Close-up of {character}, {lens}. {look}. {character} looks at {gaze_target}, never at the camera. Outfit exactly as in the pictures."},
     ]},
    {"id": "keyframe.wide", "title": "Keyframe — establishing wide", "scenario": "establishing", "models": ["gpt-image-2.5-sunburst"], "live": 3, "uses": 96, "owner": "Daniel Ortiz",
     "versions": [{"v": 3, "status": "live", "colour": "blue", "date": "2026-11-12", "score": 0.81, "approval": 0.75, "why": "Rain only on the ground plane, never on faces.",
                   "text": "Wide establishing shot of {location}, {time}. {weather} on the ground and air only. Scale: people are {scale}."}]},
    {"id": "insert.prop", "title": "Insert — prop", "scenario": "insert-prop", "models": ["gpt-image-2.5-sunburst", "nano-banana-2.1"], "live": 3, "uses": 77, "owner": "Ifeoma Bello",
     "versions": [{"v": 3, "status": "live", "colour": "green", "date": "2026-11-20", "score": 0.88, "approval": 0.83, "why": "“Exactly one” fixes duplicate props.",
                   "text": "Insert, {lens}: {action}. Exactly one {prop}."}]},
    {"id": "i2v.lipsync", "title": "Video — dialogue lip sync", "scenario": "dialogue-lipsync", "models": ["minimax-h3"], "live": 2, "uses": 58, "owner": "Sam Whitaker",
     "versions": [{"v": 2, "status": "live", "colour": "blue", "date": "2026-11-15", "score": 0.73, "approval": 0.61, "why": "Audio anchor instead of described mouth motion.",
                   "text": "{character} says the line in the audio. Head still, small natural blinks. Camera locked."}]},
    {"id": "premise.loglines", "title": "Premise — five loglines", "scenario": "logline", "models": ["opus", "sonnet"], "live": 4, "uses": 133, "owner": "Maya Chen",
     "versions": [{"v": 4, "status": "live", "colour": "buff", "date": "2026-11-09", "score": 0.9, "approval": 0.8, "why": "No culture inferred from names.",
                   "text": "Write five loglines for {idea}. Each one names a want, a wound and the thing at stake. Do not infer culture or language from names."}]},
]

RANKINGS = {
    "char-closeup": [
        {"model": "nano-banana-2.1", "bench": 0.86, "team": 0.79, "votes": 212, "approval": 0.79, "cost": 0.04, "secs": 21, "pick": True,
         "why": "Best identity hold with 2 reference pictures; team approval rose after prompt v7."},
        {"model": "gpt-image-2.5-sunburst", "bench": 0.88, "team": 0.66, "votes": 74, "approval": 0.61, "cost": 0.07, "secs": 34,
         "why": "Higher benchmark, but the team rejects it for drifting faces in wides."},
        {"model": "qwen-image-2.1", "bench": 0.74, "team": 0.58, "votes": 40, "approval": 0.52, "cost": 0.0, "secs": 48, "local": True,
         "why": "Free on the dev box. Drafts only: research licence."},
    ],
    "establishing": [
        {"model": "gpt-image-2.5-sunburst", "bench": 0.88, "team": 0.81, "votes": 61, "approval": 0.75, "cost": 0.07, "secs": 34, "pick": True,
         "why": "Best scale and weather; faces small enough not to drift."},
        {"model": "nano-banana-2.1", "bench": 0.86, "team": 0.70, "votes": 39, "approval": 0.66, "cost": 0.04, "secs": 21, "why": "Cheaper; architecture warps more."},
    ],
    "insert-prop": [
        {"model": "gpt-image-2.5-sunburst", "bench": 0.88, "team": 0.84, "votes": 33, "approval": 0.83, "cost": 0.07, "secs": 34, "pick": True, "why": "Holds exactly one prop."},
        {"model": "krea2", "bench": 0.79, "team": 0.71, "votes": 18, "approval": 0.69, "cost": 0.0, "secs": 20, "local": True, "why": "Fast local drafts."},
    ],
    "dialogue-lipsync": [
        {"model": "minimax-h3", "bench": 0.81, "team": 0.74, "votes": 58, "approval": 0.61, "cost": 0.0, "secs": 260, "local": True, "pick": True,
         "why": "Real lip sync from an audio anchor; runs on the dev box."},
        {"model": "seedance-2.0-fast", "bench": 0.84, "team": 0.63, "votes": 21, "approval": 0.52, "cost": 0.30, "secs": 90, "why": "Good motion, mouths drift off the line."},
    ],
    "motion-action": [
        {"model": "seedance-2.0-fast", "bench": 0.84, "team": 0.77, "votes": 44, "approval": 0.70, "cost": 0.30, "secs": 90, "pick": True, "why": "Best physics in the team's tests."},
        {"model": "grok-imagine-2.1", "bench": 0.72, "team": 0.69, "votes": 52, "approval": 0.64, "cost": 0.05, "secs": 40, "why": "Cheap motion check before a final."},
        {"model": "wan-3.0", "bench": 0.82, "team": 0.60, "votes": 12, "approval": 0.55, "cost": 0.25, "secs": 120, "why": "Few votes yet — the score is mostly benchmark."},
    ],
    "logline": [
        {"model": "opus", "bench": 0.93, "team": 0.88, "votes": 90, "approval": 0.80, "cost": 0.06, "secs": 25, "pick": True, "why": "Best specificity; the team keeps 4 of 5."},
        {"model": "sonnet", "bench": 0.89, "team": 0.80, "votes": 43, "approval": 0.71, "cost": 0.02, "secs": 11, "why": "A third of the cost for first drafts."},
    ],
}

FORMULA = ("score = benchmark × w + team rating × (1 − w), where w falls from 1.0 to 0.3 as votes grow "
           "(w = max(0.3, 1 − votes/150)). Approval rate and cost are shown, not mixed in. Admins can pin a model.")

RUBRICS = [
    {"id": "keyframe-v4", "title": "Keyframe rubric", "version": 4, "applies": "All image keyframes", "pass": 0.75,
     "criteria": [
         {"name": "Identity matches the reference plate", "weight": 0.25, "how": "Vision judge (Sonnet) + face-embedding distance"},
         {"name": "Gaze goes to a named target, never the lens", "weight": 0.2, "how": "Vision judge", "new": True},
         {"name": "Outfit exactly as the reference", "weight": 0.15, "how": "Vision judge"},
         {"name": "Exactly the props asked for", "weight": 0.15, "how": "Object count (code check)"},
         {"name": "Physics and scale read true", "weight": 0.15, "how": "Vision judge"},
         {"name": "No on-screen text or logos", "weight": 0.1, "how": "OCR (code check)"},
     ], "agreement": 0.87},
    {"id": "script-v2", "title": "Script rubric", "version": 2, "applies": "Script drafts and revisions", "pass": 0.7,
     "criteria": [
         {"name": "Every scene changes something", "weight": 0.3, "how": "LLM judge (Opus)"},
         {"name": "Dialogue under 3 lines a turn", "weight": 0.2, "how": "Code check"},
         {"name": "No culture inferred from names", "weight": 0.2, "how": "LLM judge"},
         {"name": "Hook in the first 10 seconds", "weight": 0.3, "how": "LLM judge"},
     ], "agreement": 0.81},
]

RUNS = [
    {"id": "run-104", "prompt": "keyframe.closeup", "v": 7, "vs": 6, "rubric": "keyframe-v4", "cases": 40, "score": 0.84, "base": 0.77,
     "pass": 34, "agreement": 0.88, "cost": 1.6, "status": "passed", "date": "2026-11-28",
     "by_criterion": [["Identity", 0.86, 0.85], ["Gaze target", 0.82, 0.41], ["Outfit", 0.88, 0.86], ["Props", 0.93, 0.92], ["Physics", 0.78, 0.77], ["No text", 0.99, 0.99]]},
    {"id": "run-103", "prompt": "i2v.lipsync", "v": 2, "vs": 1, "rubric": "keyframe-v4", "cases": 20, "score": 0.73, "base": 0.69,
     "pass": 13, "agreement": 0.79, "cost": 4.2, "status": "passed", "date": "2026-11-15", "by_criterion": []},
    {"id": "run-102", "prompt": "keyframe.wide", "v": 4, "vs": 3, "rubric": "keyframe-v4", "cases": 30, "score": 0.74, "base": 0.81,
     "pass": 19, "agreement": 0.84, "cost": 1.2, "status": "blocked", "date": "2026-11-10", "by_criterion": [],
     "note": "Worse than v3 on scale. Not promoted."},
]

CANDIDATE_RUN = {"prompt": None, "v": None, "vs": 7, "rubric": "keyframe-v4", "cases": 40, "score": 0.87, "base": 0.84, "pass": 36,
                 "agreement": 0.86, "cost": 1.6, "status": "passed", "date": "today",
                 "by_criterion": [["Identity", 0.86, 0.86], ["Gaze target", 0.91, 0.82], ["Outfit", 0.88, 0.88], ["Props", 0.93, 0.93], ["Physics", 0.8, 0.78], ["No text", 0.99, 0.99]]}

CLUSTERS = [
    {"id": "lens", "label": "Looks at the lens", "count": 14, "of": 31, "prompt": "keyframe.closeup", "status": "open",
     "examples": ["12c.jpg", "10a.jpg", "13e.jpg"],
     "suggestion": "The live prompt names a gaze target, but the Cards step often leaves {gaze_target} empty. Make the Cards step fill it for every close-up, and fail the rubric when it is missing.",
     "proposes": {"v": 8, "status": "candidate", "colour": "green", "date": "today", "score": None, "approval": None,
                  "why": "From 14 flags: “looks at the lens”. Refuse to render when no gaze target is given.",
                  "text": "Close-up of {character}, {lens}. {look}. {character} looks at {gaze_target:required}, never at the camera. Outfit exactly as in the pictures."}},
    {"id": "props", "label": "Duplicate props", "count": 7, "of": 31, "prompt": "insert.prop", "status": "fixed in v3", "examples": ["10a.jpg"],
     "suggestion": "Already fixed by “Exactly one” in Insert v3. Flags dropped from 7 a week to 1.", "proposes": None},
    {"id": "outfit", "label": "Outfit invented", "count": 6, "of": 31, "prompt": "keyframe.closeup", "status": "fixed in v6", "examples": ["07a.jpg"],
     "suggestion": "Fixed by removing clothing descriptions (v6). Keep an eye on wides.", "proposes": None},
    {"id": "scale", "label": "Wrong scale in wides", "count": 4, "of": 31, "prompt": "keyframe.wide", "status": "open", "examples": ["03a.jpg"],
     "suggestion": "Give people a size relative to a known object (“the truck is three people tall”). Test as Wide v5.", "proposes": None},
]

FLAGS = [
    {"id": "fl-3", "take": "tk-12b-2", "reason": "Looks at the lens", "note": "Eyes go to the camera, not the lamp.", "who": "Maya", "at": "2026-12-03T18:20:00", "cluster": "lens"},
    {"id": "fl-2", "take": "tk-12b-1", "reason": "Looks at the lens", "note": "Same problem as yesterday.", "who": "Daniel Ortiz", "at": "2026-12-03T11:02:00", "cluster": "lens"},
    {"id": "fl-1", "take": "tk-12c-1", "reason": "Duplicate props", "note": "Two lamps.", "who": "Ifeoma Bello", "at": "2026-12-01T16:44:00", "cluster": "props"},
]


def span(id_, name, kind, start, dur, depth, **kw):
    return dict(id=id_, name=name, kind=kind, start=start, dur=dur, depth=depth, **kw)


TRACES = [
    {"id": "tr-7790", "title": "Shot 12B · take 2", "workflow": "Film pipeline v3", "project": "THE COUNT", "status": "rejected by human",
     "at": "2026-12-03T18:02:00", "cost": 0.11, "secs": 38,
     "spans": [
         span("s1", "Cards step: shot 12B", "step", 0, 38, 0, input="Breakdown row 12B", output="Shot card 12B"),
         span("s2", "LLM · write shot card", "llm", 0.2, 9.1, 1, model="sonnet", prompt="cards.shot v5", tokens="3,812 in · 412 out", cost=0.018,
              input="Scene 12, beat 2: Nell kneels by the lamp…", output="Close-up of Nell… gaze_target: (empty)", flag="gaze_target left empty"),
         span("s3", "Prompt enhance", "llm", 9.4, 4.2, 1, model="haiku", prompt="enhance v2", tokens="610 in · 120 out", cost=0.001,
              input="Nell close-up by the lamp, looking ahead.", output="Close-up of Nell, 50mm, lit only by the brass lamp at frame left…"),
         span("s4", "Quick tags applied", "tags", 13.7, 0.1, 1, output="50mm · Static · Lamp-lit tungsten · character:Nell"),
         span("s5", "Generate image", "gen", 13.9, 21.0, 1, model="nano-banana-2.1", prompt="keyframe.closeup v6", cost=0.04, output="take 2 (10a.jpg)", refs="2 reference pictures · seed 41802"),
         span("s6", "AI judge · keyframe rubric v4", "judge", 35.0, 2.6, 1, model="sonnet", cost=0.004, output="0.62 — gaze target not named; eyes read toward camera", flag="below pass mark 0.75"),
         span("s7", "Human review", "human", 37.7, 0.3, 1, output="Rejected · “Looks at the lens” · Maya"),
     ]},
    {"id": "tr-7802", "title": "Shot 12B · take 3", "workflow": "Film pipeline v4", "project": "THE COUNT", "status": "waiting for review",
     "at": "2026-12-04T09:12:00", "cost": 0.06, "secs": 31,
     "spans": [
         span("s1", "Cards step: shot 12B", "step", 0, 31, 0),
         span("s2", "LLM · write shot card", "llm", 0.2, 7.0, 1, model="sonnet", prompt="cards.shot v6", tokens="3,840 in · 430 out", cost=0.018, output="gaze_target: the lamp flame"),
         span("s5", "Generate image", "gen", 7.4, 21.0, 1, model="nano-banana-2.1", prompt="keyframe.closeup v7", cost=0.04, output="take 3 (13e.jpg)"),
         span("s6", "AI judge · keyframe rubric v4", "judge", 28.5, 2.4, 1, model="sonnet", cost=0.004, output="0.86 — passes"),
     ]},
    {"id": "tr-7811", "title": "Premise · five loglines", "workflow": "Film pipeline v4", "project": "METRO BARTIDE", "status": "draft mode · judge passed",
     "at": "2026-12-04T08:40:00", "cost": 0.19, "secs": 52,
     "spans": [
         span("s1", "Premise step", "step", 0, 52, 0),
         span("s2", "LLM · five loglines", "llm", 0.1, 22, 1, model="opus", prompt="premise.loglines v4", tokens="8,120 in · 640 out", cost=0.08),
         span("s3", "AI judge · script rubric v2 (round 1)", "judge", 22.2, 6, 1, model="opus", cost=0.03, output="0.66 — two loglines have no stakes", flag="sent back"),
         span("s4", "LLM · revise (round 2)", "llm", 28.4, 17, 1, model="opus", prompt="premise.loglines v4", cost=0.07),
         span("s5", "AI judge (round 2)", "judge", 45.5, 6, 1, model="opus", cost=0.03, output="0.81 — passes"),
     ]},
]

TEAM = {"orgs": [{"name": "Features", "members": 12}, {"name": "Commercials", "members": 8}, {"name": "Shorts lab", "members": 5}],
        "members": [
            {"i": "MC", "name": "Maya Chen", "stage": "Pre-production", "role": "Writer"},
            {"i": "DO", "name": "Daniel Ortiz", "stage": "Pre-production", "role": "Director"},
            {"i": "IB", "name": "Ifeoma Bello", "stage": "Production", "role": "Generator"},
            {"i": "SW", "name": "Sam Whitaker", "stage": "Production", "role": "Editor"},
            {"i": "MA", "name": "Maya", "stage": "All", "role": "Organisation admin"},
        ]}

INBOX = [
    {"kind": "review", "text": "12 takes waiting for your review", "link": "#/p/the-count/shots", "project": "THE COUNT"},
    {"kind": "flag", "text": "“Looks at the lens” keeps coming back — a fix is ready to test", "link": "#/feedback/lens", "project": "All projects"},
    {"kind": "sign", "text": "Script v3 needs the Director's sign-off", "link": "#/p/metro-bartide/script", "project": "METRO BARTIDE"},
    {"kind": "budget", "text": "Generation spend this month: $412 of $2,000", "link": "#/models", "project": "Features"},
]

DATA = {"me": ME, "projects": PROJECTS, "inbox": INBOX, "takes": TAKES, "prompts": PROMPTS, "scenarios": SCENARIOS,
        "rankings": RANKINGS, "rubrics": RUBRICS, "runs": RUNS, "clusters": CLUSTERS, "flags": FLAGS, "traces": TRACES, "team": TEAM,
        "project_detail": {
            "the-count": {"process": PROCESS, "tasks": TASKS, "ideas": IDEAS, "script": SCRIPT, "shots": SHOTS, "cut": CUT},
            "metro-bartide": {"process": PROCESS, "tasks": TASKS[:3], "ideas": IDEAS[:2], "script": SCRIPT, "shots": [], "cut": []},
            "one-more-chai": {"process": PROCESS, "tasks": TASKS[4:], "ideas": [], "script": SCRIPT, "shots": SHOTS[:3], "cut": CUT[:3]},
        }}

# Copilot: first matching rule wins. "page" limits a rule to one screen. Replies can carry actions (links).
COPILOT = [
    {"page": "shots", "keys": ["why", "reject", "lens", "wrong"],
     "reply": {"text": "Takes 1 and 2 of shot 12B were rejected for looking at the lens. The trace shows the Cards step left the gaze target empty, so the image prompt had nothing to aim her eyes at. Take 3 used prompt v7 with “the lamp flame” as the target and the judge passed it at 0.86.",
               "actions": [{"label": "Open the trace", "href": "#/traces/tr-7790"}, {"label": "See the fix in Feedback", "href": "#/feedback/lens"}]}},
    {"page": "brainstorm", "keys": [],
     "reply": {"text": "Three more directions, each with a different engine:\n1. The board as a clock: every cut is a tag moving.\n2. Nell never speaks above a whisper until the last line.\n3. The foreman's view: he has to decide who goes down.",
               "actions": [{"label": "Add all three as cards", "href": "#/p/the-count/brainstorm"}]}},
    {"page": "models", "keys": [],
     "reply": {"text": "For a photoreal character close-up I'd use Nano Banana 2.1: it scores slightly below GPT Image 2.5 on benchmarks, but your team approves 79% of its takes against 61%. Use Qwen-Image on the dev box for free drafts first.",
               "actions": [{"label": "Compare on 10 shots", "href": "#/evals"}]}},
    {"page": "library", "keys": [],
     "reply": {"text": "v7 is live. It came from 14 “looks at the lens” flags and raised the gaze score from 0.41 to 0.82 in run-104. A candidate v8 is waiting: it refuses to render when no gaze target is given.",
               "actions": [{"label": "Run the eval on v8", "href": "#/evals"}]}},
    {"page": "edit", "keys": [],
     "reply": {"text": "Done in the preview: trimmed 12C to 1.6 s so the cut lands on the glove, and moved the VO 8 frames earlier. In the real app this edits the HyperFrames timeline and you can undo it.",
               "actions": []}},
    {"page": None, "keys": ["budget", "cost", "spend", "money"],
     "reply": {"text": "This month: $412 of $2,000. 31% went to takes that were later rejected; 14 of those were the lens problem, which v7 should stop.",
               "actions": [{"label": "Open Feedback", "href": "#/feedback"}]}},
    {"page": None, "keys": ["what next", "next", "today", "where"],
     "reply": {"text": "Three things need you: 12 takes to review on THE COUNT, the lens fix waiting to be tested, and the Director's sign-off on METRO BARTIDE's script.",
               "actions": [{"label": "Review takes", "href": "#/p/the-count/shots"}]}},
]
COPILOT_FALLBACK = {"text": "This is the preview, so I only have a few prepared answers. Try: “why was this rejected?”, “what's next?”, or “how much have we spent?”.", "actions": []}
