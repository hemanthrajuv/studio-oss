# invitations Specification

## Purpose

Lets owners and producers bring people into a workspace or one project with a chosen role, by email or by
a shareable link, and lets them remove people again.

## Requirements

### Requirement: Invite by email
The system SHALL let a person with the permission to manage members invite an email address with a role and, optionally, one project. The invitation SHALL be sent by email and SHALL also be shown to the inviter as a copyable link.

#### Scenario: Email invitation
- **WHEN** a producer invites ana@example.com as artist
- **THEN** a pending invitation is listed, an email with an accept link is sent, and the link is shown to the producer

#### Scenario: Email-bound acceptance
- **WHEN** someone signed in as a different email opens that invitation
- **THEN** acceptance is refused and the invitation stays pending

### Requirement: Invite by link
The system SHALL let a person with the permission to manage members create an invitation link with a role, an optional project, an expiry and a maximum number of uses, which anyone holding the link can accept until it expires or is used up.

#### Scenario: Link used up
- **WHEN** a link with a limit of three uses has been accepted three times
- **THEN** a fourth person opening it is told the link is no longer valid

### Requirement: Role ceiling for inviters
The system SHALL refuse an invitation whose role is owner unless the inviter is an owner.

#### Scenario: Producer invites an owner
- **WHEN** a producer creates an invitation with the owner role
- **THEN** the request is refused with 403

### Requirement: Accept an invitation
The system SHALL add the person who accepts a valid invitation to the inviting workspace with the invitation's role (and project role, if it names a project), creating an account first if they have none. Accepting SHALL never remove them from any other workspace.

#### Scenario: New person accepts
- **WHEN** a person without an account opens an invitation and signs up
- **THEN** their account is created, they join the inviting workspace with the given role, and it becomes their active workspace

#### Scenario: Existing person accepts
- **WHEN** a person who already has a workspace accepts
- **THEN** they can switch between their own workspace and the new one

#### Scenario: Already a member
- **WHEN** a current member accepts an invitation to the same workspace
- **THEN** no duplicate membership is created and their role is unchanged

### Requirement: Invitations expire and can be revoked
The system SHALL end an invitation after its expiry (7 days unless set otherwise) or when a manager revokes it; an ended invitation SHALL not be accepted.

#### Scenario: Expired invitation
- **WHEN** a person opens an invitation 8 days after a 7-day invitation was made
- **THEN** they are told it has expired and nothing is joined

#### Scenario: Revoked invitation
- **WHEN** a producer revokes a pending invitation and the invitee then opens it
- **THEN** they are told it is no longer valid

### Requirement: Invitation secrets are not stored
The system SHALL store only a hash of each invitation token, so the database alone cannot be used to accept an invitation.

#### Scenario: Lookup by token
- **WHEN** an invitation link is opened
- **THEN** it is matched by hashing the token, and the raw token appears nowhere in the database

### Requirement: Remove a member
The system SHALL let a person with the permission to manage members remove a member, which ends that person's access to the workspace on their next request while keeping everything they made.

#### Scenario: Removed artist
- **WHEN** a producer removes an artist
- **THEN** the artist's next request in that workspace answers 404, and their projects, assets and jobs remain with their name attached
