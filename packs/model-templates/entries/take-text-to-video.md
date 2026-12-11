---
# SPDX-License-Identifier: CC-BY-4.0
id: take-text-to-video
kind: prompt
title: Take from text (text-to-video models)
key: take.text-to-video
model_families: [wan, seedance, minimax, kling, veo, runway]
variables: [camera, subject, action, setting, light, style]
samples:
  - camera: wide shot, slow pan right
    subject: a line of miners with head lamps
    action: walk out of the tunnel into the rain
    setting: a hillside mine entrance in the monsoon
    light: grey overcast daylight, head lamps glowing warm
    style: photoreal, muted colour
tags: [take, video]
sources:
  - title: Veo on Vertex AI video generation prompt guide
    url: https://docs.cloud.google.com/vertex-ai/generative-ai/docs/video/video-gen-prompt-guide
    accessed: 2026-12-10
  - title: "How to Write Effective Text-to-Video Prompts: A Full Guide (Kling AI)"
    url: https://kling.ai/quickstart/text-to-video-prompt-guide
    accessed: 2026-12-10
  - title: Prompting Guide | Runway Academy
    url: https://academy.runwayml.com/prompt-guide
    accessed: 2026-12-10
---
{{camera}} of {{subject}} who {{action}} in {{setting}}. {{light}}. {{style}}. One continuous shot; nobody looks into the lens.
