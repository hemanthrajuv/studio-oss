---
# SPDX-License-Identifier: CC-BY-4.0
id: take-image-to-video
kind: prompt
title: Take from a keyframe (image-to-video models)
key: take.image-to-video
model_families: [wan, seedance, minimax, kling, veo, runway, grok-imagine]
variables: [camera, action, background]
samples:
  - camera: slow push-in
    action: Nell lifts the lamp to eye level and turns it toward the tunnel wall
    background: dust drifts slowly through the lamp light
  - camera: fixed camera
    action: Arun reads the clipboard, then looks up at Nell
    background: nothing else moves
tags: [take, video]
sources:
  - title: Prompting Guide | Runway Academy
    url: https://academy.runwayml.com/prompt-guide
    accessed: 2026-12-10
  - title: "Image-to-Video Guide: How to Control Motion in Your Photos (Kling AI)"
    url: https://kling.ai/quickstart/image-to-video-guide
    accessed: 2026-12-10
  - title: Text-to-video image-to-video prompt guide | Wan video generation - Alibaba Cloud Model Studio
    url: https://www.alibabacloud.com/help/en/model-studio/text-to-video-prompt
    accessed: 2026-12-10
  - title: Dreamina-Seedance-2.0 series prompt guide (BytePlus ModelArk)
    url: https://docs.byteplus.com/docs/en/modelark/seedance-2-0-prompt-guide.md
    accessed: 2026-12-10
---
The camera holds one move: {{camera}}. {{action}}, in one slow, continuous motion. {{background}}. One continuous shot with no cuts; faces, outfits and props stay as in the first frame.
