# Proposal

## Why

After generation (changes 6 and 7) a maker has keyframes and video takes but no way to judge them in Studio:
no reasoned rejection, no sign-off before paid animation, no side-by-side look, no frame notes, no client
round. Rejections are the raw material of the learning loop (change 9), so they must be captured with full
lineage before that change can learn from them.

## What Changes

- Approve or reject any keyframe or take version in two clicks: a fixed reason list plus an optional note.
  A rejection creates a **flag** that carries a snapshot of everything that made the output. Verdicts are
  append-only; revoking an approval marks outputs made from it "needs a look".
- Review gates: a keyframe cannot be animated until the gate's named approver has approved that exact
  version. A blocked action says which gate, which version and whom it waits on, on every path (button,
  API, copilot, MCP).
- A compare viewer for two takes or two versions: side by side or wipe, synced playback, images and video,
  with the lineage differences listed.
- Comments pinned to an exact frame, with drawing, threads and resolve; any comment can become a task.
- Client review: group outputs into a deliverable, send a link, the client comments and decides without an
  account, rounds are counted per deliverable, and the link expires and can be revoked.
- Automatic checks: every new keyframe or take is sampled into a frame grid and scored by an AI judge
  against a rubric; results show per-criterion scores and usable time spans. A check never approves or
  rejects; it only sorts likely failures to the top of the review queue.
- Review queue per project, and review events that later changes subscribe to (learning loop).

Use cases delivered: V1, V2, V3, V4, V5, V6 (plan items REV-1 to REV-6).

Out of scope: clustering flags into patterns, prompt versions and evals (learning-loop); the salvage menu
on a rejected take (takes-and-edits); review of timeline renders and exports (edit-and-delivery reuses
these capabilities later); editable reason lists; email notifications to clients (the producer copies the
link); live multi-user cursors on the viewer.

## Capabilities

### New Capabilities
- `take-review`: approving or rejecting a keyframe or take version with a reason, the lineage-linked flag
  a rejection creates, verdict history, downstream "needs a look", and the project review queue.
- `review-gates`: per-item sign-off by a named approver that blocks downstream actions (animate a keyframe)
  until given, with an explanation wherever the action is attempted.
- `compare-viewer`: comparing two outputs or versions side by side or as a wipe with synced playback and a
  list of what differs.
- `frame-comments`: comments pinned to an exact frame with drawings, threads, resolution and conversion to
  tasks.
- `client-review`: deliverables sent to clients by expiring, revocable link, account-free comments and
  decisions, and rounds counted per deliverable.
- `auto-checks`: automatic frame-grid plus rubric-judge checks on every new output, with usable spans,
  that inform but never replace human review.

### Modified Capabilities
(none)

## Impact

- API: new package `studio.review` (verdicts, flags, gates, comments, deliverables, auto-checks), migration
  for its tables, review event hooks, a gate guard called by the animate endpoint of takes-and-edits.
- Model gateway: gains image attachments (asset ids) so the judge can see frames; additive, fake adapter
  covers it in tests.
- Workers: `review.framegrid` (render pool, ffmpeg) and `review.judge` (llm pool) job kinds.
- Web: take review panel, review queue, compare viewer, frame comment layer with drawing, deliverables and
  rounds (team only), guest review page `/r/[token]`, project settings → Review.
- Depends on: people-and-roles (permission registry, `Principal`, `shares.visible()` for client members, team mode), projects-and-board
  (tasks, stage-gates approvers, activity-log), generation-core (keyframes and lineage), takes-and-edits
  (video takes and the animate action).
