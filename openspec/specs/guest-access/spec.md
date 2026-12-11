# guest-access Specification

## Purpose

Lets a producer give a client who has an account access to exactly the items they choose inside a project,
and take that access away at once.

## Requirements

### Requirement: Guests see only shared items
The system SHALL show a member whose effective role on a project is client only the items of that project that have been shared with them, plus the project's title. Every other item of the project SHALL answer 404 to them, in lists and by id.

#### Scenario: Shared and unshared items
- **WHEN** a producer shares one script version of project P with a client and the client lists P's items
- **THEN** the client sees that version and nothing else from P

#### Scenario: Guessing an id
- **WHEN** the client requests an unshared item of P by its id
- **THEN** the system answers 404

### Requirement: Share items with a guest
The system SHALL let a person with the permission to manage shares share one or more items of a project with a client member of that project, recording who shared what and when.

#### Scenario: Share
- **WHEN** a producer shares two keyframes with a client
- **THEN** both appear in the client's view of the project and the shares list who shared them and when

#### Scenario: Not a guest of this project
- **WHEN** a producer tries to share an item with someone who holds no role on that project
- **THEN** the request is refused with 422

### Requirement: Revoke access
The system SHALL let a person with the permission to manage shares revoke a single share or all of a guest's access to a project, effective on the guest's next request.

#### Scenario: Revoke one share
- **WHEN** a producer revokes the share of one keyframe
- **THEN** the client's next request for it answers 404 and their other shares still work

#### Scenario: Remove the guest from the project
- **WHEN** a producer removes the client from project P
- **THEN** the client no longer sees P in their project list and every share on P is revoked

### Requirement: Guests never see team internals
The system SHALL not show a guest member lists, spend, tasks, prompts, model settings or activity of a project, even for shared items.

#### Scenario: Guest asks for spend
- **WHEN** a client requests the project's spend report
- **THEN** the system refuses with 403
