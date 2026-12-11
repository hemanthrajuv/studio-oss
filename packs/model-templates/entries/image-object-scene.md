---
# SPDX-License-Identifier: CC-BY-4.0
id: image-object-scene
kind: prompt
title: Object scene (image models)
key: image.object-scene
model_families: [gpt-image, nano-banana, qwen-image, krea, flux]
variables: [style, subject, count, colour, position]
samples:
  - style: photograph in soft daylight, sharp focus
    subject: A photo of a green teapot and two lemons on a wooden table
    count: Exactly one teapot and exactly two lemons, no more and no fewer
    colour: The teapot is green and the lemons are yellow
    position: The lemons are to the right of the teapot, as the viewer sees it
tags: [image, objects, benchmark]
sources:
  - title: Building a Good Prompt (FLUX, Black Forest Labs)
    url: https://docs.bfl.ai/guides/prompting_unified_building
    accessed: 2026-12-11
  - title: Image prompting (OpenAI API docs)
    url: https://developers.openai.com/api/docs/guides/image-prompting
    accessed: 2026-12-11
  - title: "GenEval: An Object-Focused Framework for Evaluating Text-to-Image Alignment (arXiv 2310.11513)"
    url: https://arxiv.org/abs/2310.11513
    accessed: 2026-12-11
  - title: Text-to-Image Diffusion Models Cannot Count, and Prompt Refinement Cannot Help (arXiv 2503.06884)
    url: https://arxiv.org/abs/2503.06884
    accessed: 2026-12-11
---
{{style}}. {{subject}}. {{count}}. {{colour}}. {{position}}.
Every named object is whole, in focus and clearly apart from the others. Nothing else is in frame: no other
objects, no people unless named, no text or lettering, a plain uncluttered background.
