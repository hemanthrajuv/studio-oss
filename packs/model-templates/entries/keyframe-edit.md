---
# SPDX-License-Identifier: CC-BY-4.0
id: keyframe-edit
kind: prompt
title: Near-miss keyframe edit
key: keyframe.edit
model_families: [gpt-image, nano-banana, qwen-image, flux]
variables: [change, keep]
samples:
  - change: turn her eyes toward the lamp in her hands
    keep: her face, hair, outfit, the tunnel and the light
tags: [keyframe, edit]
sources:
  - title: Image prompting (OpenAI API docs)
    url: https://developers.openai.com/api/docs/guides/image-prompting
    accessed: 2026-12-10
  - title: GitHub - QwenLM/Qwen-Image
    url: https://github.com/QwenLM/Qwen-Image
    accessed: 2026-12-10
  - 'House lessons (craft/house-lessons.md), "Near-miss frame: edit it"'
---
Change only this: {{change}}. Keep everything else exactly as it is in the picture: {{keep}}, the framing and the colours.
