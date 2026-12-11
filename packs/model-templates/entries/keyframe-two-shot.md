---
# SPDX-License-Identifier: CC-BY-4.0
id: keyframe-two-shot
kind: prompt
title: Two-person keyframe
key: keyframe.two-shot
scenario: dialogue-two-shot
model_families: [gpt-image, nano-banana, qwen-image, krea, flux]
variables: [framing, first, second, exchange, setting, light]
samples:
  - framing: medium two-shot, three-quarter angle on both, eye level
    first: Nell, on the left, in her orange site jacket
    second: Arun, on the right, holding a clipboard
    exchange: Nell hands Arun the lamp and watches his face
    setting: the tunnel mouth at dusk
    light: soft daylight from the tunnel entrance behind them
tags: [keyframe, image, people]
sources:
  - title: How to create effective image prompts with Nano Banana — Google DeepMind
    url: https://deepmind.google/models/gemini-image/prompt-guide/
    accessed: 2026-12-10
  - title: Image prompting (OpenAI API docs)
    url: https://developers.openai.com/api/docs/guides/image-prompting
    accessed: 2026-12-10
  - House lessons (craft/house-lessons.md), "Two-person shots" and "Nobody looks into the lens"
---
Photoreal film still. {{framing}}. Exactly two people: {{first}}; {{second}}. {{exchange}}; they look at each other, not at the camera. {{setting}}. {{light}}.
Each keeps the face, hair and outfit exactly as in their own reference picture.
