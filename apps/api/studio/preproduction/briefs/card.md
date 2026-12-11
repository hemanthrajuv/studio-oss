---
id: card
version: 1
ported_from: prototype/server/briefs.py card(), CARD_SHAPE, PROMPT_RULE
---
Write the pre-production {kind} card for: {focus}.
Stay consistent with every approved card above.
-- prompt_rule --
Reference prompts go in fenced blocks marked ```prompt so the generation stage
can pick them up. Write each prompt as plain visual description for an image model: subject,
framing, lens, light, palette, texture. No story words, no names, no feelings — only what a
camera would see.
-- pictures --
The filmmaker kept these reference pictures for this card. They come with this message in order,
as Picture 1, Picture 2 and so on; look at each one before writing. Describe what to take from them
in the card's own words — the prompts must stand on their own, never say 'as in the reference'.
{pictures}
-- no_notes --
Improve the previous version where it is weakest.
-- structured --
Answer by filling the output schema, not in Markdown: the readable card is rendered from it. Each
section of the shape above has its field. Prompts go in their fields as plain text, without the
```prompt fences; the prompt rule still holds for what they say.
-- scene_beats --
The scene has these beats, in order: {beats}. Give exactly one shot plan per beat, in that order,
with `beat_id` set to the beat's id. `keyframe_origin` is `new` for a new image or
`previous_last_frame` when the shot starts on the last frame of the shot before.
-- lessons --
HOUSE LESSONS — rules learned from our own rejected outputs. They override general craft advice where they disagree:

{text}
-- shape_character --
# {title}

## Who they are
## The wound layer
Ghost → wound → lie. Specific. Never on screen; every scene knows it.
## Want vs need
## Look
Age, build, face, hair, skin, hands, distinguishing marks — specific enough to lock a face.
## Wardrobe
Per scene or life-stage. Fabric, colour, wear.
## How they move and speak
## Never
Things this person would never do, wear or say.
## Reference sheet prompt
One ```prompt block: a 3-panel character sheet (front, three-quarter, profile), full figure,
flat 18% neutral grey background, shadowless even light.
## Continuity locks
Bullets that must hold in every frame.
-- shape_location --
# {title}

## What this place is to the story
## Look
Architecture, materials, scale, what's worn and what's new.
## Light
By time of day as the script uses it.
## Sound
## The frame that sells it
## Reference prompt
One ```prompt block, empty of people.
## Continuity locks
-- shape_prop --
# {title}

## What it carries
The meaning it holds, where it's planted and where it pays off.
## Look
Material, size, age, wear, colour.
## Where it appears
Scene and beat ids.
## Reference prompt
One ```prompt block, the object alone on a neutral surface.
## Continuity locks
-- shape_scene --
# {title}

## The scene's job
One line: the gap between expectation and result.
## Blocking
Where everyone is, how they move.
## Shot plan
For EACH beat in this scene, a subsection `### Beat <id>` with:
- **Shot** — size, angle, lens (mm), camera move with start and end framing
- **Light & palette**
- **Keyframe prompt** — a ```prompt block for the still that starts the shot
- **Motion prompt** — a ```prompt block: one action, bounded camera, constraints written positively
- **Seconds** · **Transition in/out** · **Keyframe origin** (new image, or last frame of previous shot)
## Sound
## Continuity
What must match the scenes either side.
-- shape_music --
# {title}

## The music's job in this film
## Cue sheet
A table: Cue | Scenes/beats | Emotional spec | Tempo/feel | Instrumentation | Prominence |
Diegetic? | Soundalike reference | Licensing plan
## Silences
Where music must stop, and why the silence is earned.
## Recurring motif
## Generation notes
Style-prompt drafts for each original cue, in ```prompt blocks.
