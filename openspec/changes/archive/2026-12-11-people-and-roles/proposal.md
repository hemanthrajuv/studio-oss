# Proposal

## Why

Foundations gives every account a private workspace, but a production house needs to bring in a producer,
a director, artists and a client, and to trust that each one can only do what their role allows, even
through the API. Owners also need to see who spent what before generation (the expensive part) arrives.
This change adds people to a workspace without making a solo maker see any of it.

## What Changes

- Seven roles (owner, producer, director, artist, editor, reviewer, client) replace foundations' `member`
  role, with one server-side permission table checked by the `require(permission)` dependency that
  foundations stubbed. Existing `member` rows become `producer`.
- Project-scoped roles: a person can hold a different role on one project, and clients and reviewers
  can be limited to the projects they are added to.
- Invitations by email or by link, each carrying a role and optionally a project; they expire, can be
  revoked, and accepting one adds the person to the existing workspace (S2: a solo workspace becomes a
  team with all its work intact).
- Guest access for clients with an account: they see only the projects and items explicitly shared
  with them, and a share can be revoked at once.
- A usage ledger that records every model call (and, later, every generation run) against the person,
  project and model that caused it, with a spend report and CSV export.
- Team-only UI (Team page, roles, spend by person) is hidden while the workspace has one member.
- A permissions endpoint so the web app and, later, the copilot hide what the user cannot do.

Use cases delivered: S2, S3, S4, M7 (plan items ORG-1 to ORG-5). S1 is kept: sign-up still lands in a
workspace of one with no organisation screens.

Out of scope:
- No-account client review links, rounds and frame comments (review-and-approval: client-review).
- API tokens and their scopes (copilot-and-mcp: api-tokens); this change only makes `require()` work
  for any signed-in principal so tokens can plug in.
- Budgets, warnings at 80% and the activity log (projects-and-board).
- Generation cost quotes (generation-core: cost-quotes); this change only records actual spend.
- SSO, SCIM, custom roles, per-organisation billing.

## Capabilities

### New Capabilities
- `roles-and-permissions`: the seven roles, workspace and project role assignment, the permission table
  and its server-side enforcement, and team mode versus solo mode.
- `invitations`: inviting people by email or link with a role, accepting, expiring and revoking
  invitations, and removing members.
- `guest-access`: limiting account-holding clients to the projects and items shared with them, and
  revoking shares.
- `usage-and-spend`: recording who spent what on which project and model, and reporting and exporting it.

### Modified Capabilities
(none; foundations is not archived yet, so its capabilities have no main specs. This change builds on
`accounts` and `tenancy` without changing their requirements.)

## Impact

- API: new modules `studio/people/` (roles, permissions, invitations, shares) and `studio/usage/`;
  `require()` stub in `studio/tenancy` replaced by the real check; model gateway writes usage entries.
- Database: migration 0002 (role enum, `project_members`, `invitations`, `shares`, `usage_events`),
  data migration `member` → `producer`.
- Web: Team page, Invite dialog, accept-invite page, Spend page; sidebar gains Team and Spend only in
  team mode; `useCan(permission)` hook.
- New optional dependency: SMTP settings for invitation email (console mailer in dev, fake in tests).
- Later changes register their own permissions in the table and call the share check when listing items.
