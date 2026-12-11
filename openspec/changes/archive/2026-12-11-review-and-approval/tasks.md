# Tasks

## 1. Data and subjects

- [x] 1.1 Migration for `review_verdicts`, `review_flags`, `review_marks`, `review_gate_rules`, `review_comments`, `client_deliverables`, `client_rounds`, `client_links`, `client_link_sessions`, `auto_checks`, `project_review_settings` with company_id RLS policies and grants, and the `client_link_by_token_hash()` SECURITY DEFINER function; verify `alembic upgrade head` / `downgrade -1` succeed and the foundations isolation test covers the new tables
- [x] 1.2 Subject resolver `review.subjects.get(kind, id)` for keyframe and take versions (project, shot, media, fps, duration, source keyframe, lineage); verify pytest resolves both kinds and returns 404 for another tenant's id
- [x] 1.3 Register permissions `review.verdict`, `review.queue.view`, `review.gates.manage`, `review.clients.manage`, `review.autocheck.run` with people-and-roles `register()` using the role mapping from design (reuse `projects.view`, `comments.create`, `tasks.edit`); verify the permission-table test lists them per role

## 2. Verdicts and flags (take-review)

- [x] 2.1 `POST /review/{kind}/{id}/verdict` and `GET /review/{kind}/{id}`: append-only verdicts, fixed reason codes, note required for `other`, flag with lineage snapshot on reject, activity-log entry, `verdict_recorded`/`flag_created` hooks; verify pytest for approve, reject, other-without-note 400, change of mind keeps history, snapshot unchanged after a preset edit, artist gets 403
- [x] 2.2 Needs-a-look marks: rejecting an approved keyframe marks takes made from it, re-approval clears; verify pytest with a keyframe and two takes
- [x] 2.3 `GET /projects/{id}/review-queue` and `GET /projects/{id}/flags`; verify pytest ordering (likely fails first, then by shot) and that needs-a-look items appear
- [x] 2.4 Web: take page verdict panel (Approve, reason chips, note, Reject and flag), history list, needs-a-look banner, and review queue page; verify Playwright: reject a take with "looks at the lens" in two clicks, see the flag in history, approve another from the queue

## 3. Review gates

- [x] 3.1 Gate rules endpoints, approver resolution (rule user/role → generation stage approver → owner) and `require_open` guard with the gated-action registry; call it from the takes-and-edits animate endpoint before quoting; verify pytest: unsigned → 409 body with gate, subject, version, approver; signed by approver → allowed; approved by non-approver → 409; role approver satisfied by any holder of the role; gate off → allowed; solo owner approval opens it; registry test hits every gated endpoint
- [x] 3.2 Web: Animate button shows the 409 explanation inline; Project settings → Review gate section shown only in team mode; verify Playwright for team (explanation visible, approver changeable) and solo (no gate settings rendered)

## 4. Compare viewer

- [x] 4.1 `GET /review/compare` with signed URLs, fps, duration and lineage diff; verify pytest: seed-only difference lists only the seed, cross-tenant subject → 404
- [x] 4.2 Web `CompareViewer` (side by side, wipe, one clock, frame step, shorter clip holds last frame) for images and video; verify Playwright with two fixture clips: after stepping, both players report the same frame number; wipe divider drags

## 5. Frame comments

- [x] 5.1 Comment endpoints (create on frame/point with drawing, reply, edit own, resolve, reopen) scoped to the subject version under `comments.create`; verify pytest including a client member limited to shared items (`shares.visible`) and comments not carried to a new version
- [x] 5.2 `POST /comments/{id}/task` creating a projects-and-board task tied to the shot and linking both ways; verify pytest (task exists with assignee and due date, comment shows task) and 403 without `tasks.edit`
- [x] 5.3 Web comment layer: pin at current frame, SVG drawing in 0..1 coordinates, thread, resolve, "make task"; verify Playwright: comment on frame 57, reopen it and the player seeks to frame 57 with the drawing at the same relative place after resizing

## 6. Client review

- [x] 6.1 Deliverables, rounds and links endpoints (token hashed, expiry default 14 days, revoke, new round closes previous), all 404 outside team mode; verify pytest for create, round 2 numbering, expiry, revoke, solo 404
- [x] 6.2 Link sessions (`/review-links/{token}/session`, `studio_review` cookie, expiry and revocation re-checked per request) and link-session endpoints with their own serializers (current round only, no lineage/cost/internal comments), comment and one decision per round; verify pytest: other project item → 404, internal comment absent, revoked link stops an open session, second decision refused, response field allowlist test
- [x] 6.3 Web: deliverables page (team mode only) and guest page `/r/[token]` with name prompt, items, player, comments, approve / request changes; verify Playwright: producer sends a link, client comments in a fresh browser context without an account, requests changes, producer sends round 2 and sees "round 2"

## 7. Automatic checks

- [x] 7.1 Model gateway image attachments (`images=[asset_id]`) across claude_cli, anthropic and fake adapters; verify unit tests for command/body construction and that the fake adapter records the images
- [x] 7.2 Built-in rubrics file (`keyframe-basics`, `take-basics`, v1) and loader; completion hook enqueueing checks when enabled; `review.framegrid` job (ffmpeg contact sheet with time labels); verify pytest with a fixture clip produces a grid asset with the configured tile count, and checks-off projects enqueue nothing
- [x] 7.3 `review.judge` job: schema output via the fake adapter, weighted score, pass rule, usable spans, failure path with error and re-run endpoint; verify pytest: recorded judge output with a failing tile after 3.5 s gives usable span 0.0–3.5, failure shows "check failed", no verdict is ever written
- [x] 7.4 Web auto-check card on the take page (score, criteria notes, usable spans, open grid, re-run) and "likely fails" label in the queue; project setting toggle; verify Playwright with a seeded check result

## 8. Integration

- [x] 8.1 End-to-end: seed project → keyframe → gate blocks animate → director approves → take generated (mock provider) → auto-check → reviewer rejects with reason → flag listed with lineage; verify one Playwright run passes and no real model is called (fake adapter assertion)
- [x] 8.2 Update `docs/technical.md` with the review module, permissions and job kinds; verify links and commands in the section resolve

## Workflow follow-up

- Archive the change after verification.
