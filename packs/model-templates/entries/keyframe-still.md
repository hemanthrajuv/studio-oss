---
# SPDX-License-Identifier: CC-BY-4.0
id: keyframe-still
kind: prompt
title: Keyframe still (image models)
key: keyframe.still
model_families: [gpt-image, nano-banana, qwen-image, krea, flux]
variables: [framing, subject, action, gaze, setting, light, style]
samples:
  - framing: medium close-up at eye level, 50 mm field of view
    subject: Nell, a mine surveyor in her forties
    action: wipes coal dust from a brass safety lamp
    gaze: the lamp's glass in her hands
    setting: a narrow timbered tunnel, wet walls catching the light
    light: the lamp is the only source, warm and low from frame left
    style: photoreal film still, natural skin texture
tags: [keyframe, image]
sources:
  - title: Building a Good Prompt (FLUX, Black Forest Labs)
    url: https://docs.bfl.ai/guides/prompting_unified_building
    accessed: 2026-12-10
  - title: How to create effective image prompts with Nano Banana — Google DeepMind
    url: https://deepmind.google/models/gemini-image/prompt-guide/
    accessed: 2026-12-10
  - title: Image prompting (OpenAI API docs)
    url: https://developers.openai.com/api/docs/guides/image-prompting
    accessed: 2026-12-10
  - House lessons (craft/house-lessons.md), "People and performance" and "Prompt writing"
---
{{style}}. {{framing}}. {{subject}} {{action}}, looking at {{gaze}}, not at the camera. {{setting}}. {{light}}.
Everyone in frame keeps the face, hair and outfit exactly as in their reference picture.
