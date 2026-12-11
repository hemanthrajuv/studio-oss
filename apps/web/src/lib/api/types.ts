// SPDX-License-Identifier: AGPL-3.0-or-later
// Shapes the web app uses: aliases of the generated OpenAPI schema (pnpm gen:api).
import type { components } from "./schema";

type S = components["schemas"];

export type User = S["UserOut"];
export type Org = S["OrgOut"];
export type Me = S["Me"];
export type Project = S["ProjectOut"];
export type Asset = S["AssetOut"];
export type SignedUrl = S["MediaUrl"];
export type Job = S["JobOut"];

// ---- people-and-roles -------------------------------------------------------------------------
/** Me.workspace: the active workspace (null when the person has none). name is the company's. */
export type Workspace = S["WorkspaceOut"];
export type MyPermissions = S["MyPermissions"];
export type Member = S["MemberOut"];
export type Invitation = S["InvitationCreated"] | S["InvitationOut"];
export type InvitationState = S["InvitationOut"]["state"];
export type InvitationPreview = S["InvitationPreview"];
export type InvitationAccepted = S["InvitationAccepted"];
export type ProjectMember = S["ProjectMemberOut"];
export type Share = S["ShareOut"];
export type SpendGroup = S["Group"];
export type UsageEntry = S["Entry"];
/** GET /spend and GET /me/usage (the latter: only the caller's own entries). */
export type SpendReport = S["SpendReport"];
