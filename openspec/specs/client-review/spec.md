# client-review Specification

## Purpose

Lets a production house send a client the outputs to approve by link, collect the client's frame comments and decision without the client needing an account, and count review rounds per deliverable.

## Requirements

### Requirement: Deliverables
The system SHALL let a person with client-review permission group chosen output versions of a project into a named deliverable.

#### Scenario: Create a deliverable
- **WHEN** a producer creates "Keyframes, scenes 10–13" with 12 approved keyframe versions
- **THEN** the deliverable lists those 12 versions in order

### Requirement: Send by link
The system SHALL create, for a deliverable, a review link that opens its current round for anyone holding it, without an account, until the link expires (14 days by default, settable) or is revoked.

#### Scenario: Client opens the link
- **WHEN** a client opens a valid review link and enters their name
- **THEN** they see the round's items and can play, compare and comment on them

#### Scenario: Expired or revoked link
- **WHEN** a link is used after its expiry or after the producer revoked it
- **THEN** nothing of the deliverable is shown and the page says the link is no longer valid

### Requirement: Client sees only what is shared
The system SHALL show a link holder only the items of the deliverable's current round, with no prompts, lineage, costs, internal comments or other project items, through the API as well as the page.

#### Scenario: Guessing another item
- **WHEN** a link holder requests a take of the same project that is not in the deliverable
- **THEN** the system answers 404

#### Scenario: Internal comments hidden
- **WHEN** a take in the deliverable has internal team comments
- **THEN** the client sees only comments made in the client review

### Requirement: Rounds counted per deliverable
The system SHALL number each send of a deliverable as a round, starting at 1; sending a changed set of versions opens the next round and closes the previous one, keeping its comments and decision.

#### Scenario: Second round
- **WHEN** the producer replaces two keyframes with new versions and sends again
- **THEN** the deliverable shows round 2 to the client and the team, and round 1 stays readable with its comments

### Requirement: Client decision per round
The system SHALL let the client approve the round or request changes, once per round, recording their name and time; the team sees the decision on the deliverable.

#### Scenario: Changes requested
- **WHEN** the client requests changes on round 1
- **THEN** the deliverable shows "changes requested, round 1" with the client's name, and the producer can send round 2

### Requirement: Team-only feature
The system SHALL not show deliverables, client links or rounds in a workspace of one.

#### Scenario: Solo maker
- **WHEN** a solo maker opens a project
- **THEN** there is no client review entry anywhere in the interface
