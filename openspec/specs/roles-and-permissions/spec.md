# roles-and-permissions Specification

## Purpose

Defines the seven workspace roles, how a role is given for a whole workspace or for one project, and the
single server-side permission table that decides what each role may do, whether through the app or the API.

## Requirements

### Requirement: Seven roles
The system SHALL give every member of a workspace exactly one workspace role out of owner, producer, director, artist, editor, reviewer and client. The person who creates a workspace is its owner.

#### Scenario: New workspace
- **WHEN** a person signs up
- **THEN** they are the owner of their new workspace and the only member

#### Scenario: Unknown role refused
- **WHEN** someone tries to give a member a role that is not one of the seven
- **THEN** the request is refused with 422 and the member's role is unchanged

### Requirement: One permission table
The system SHALL decide every protected action by looking up the actor's effective role in one permission table that maps each named permission to the roles that hold it. Features SHALL add their permissions to this table rather than checking roles themselves.

#### Scenario: Role lacks the permission
- **WHEN** an artist calls an endpoint that needs the permission to manage members
- **THEN** the request is refused with 403 naming the missing permission, and nothing changes

#### Scenario: Role holds the permission
- **WHEN** a producer calls the same endpoint
- **THEN** the action is carried out

#### Scenario: Every role tested
- **WHEN** the test suite runs
- **THEN** every permission in the table is checked against every role, expecting allow or deny as the table says

### Requirement: Enforced on the server for every caller
The system SHALL apply the permission check on the server for every request, whatever the client, so that a hidden button grants nothing and a direct API call is held to the same limits as the app.

#### Scenario: Direct API call
- **WHEN** a client-role member sends a hand-crafted request to edit a project they can view
- **THEN** the server refuses it with 403

### Requirement: Project roles
The system SHALL let a person be given a role on one project that applies there instead of their workspace role. A member whose workspace role is client SHALL see only projects they hold a project role on.

#### Scenario: Promoted on one project
- **WHEN** an artist is made director of project P
- **THEN** they can approve on P and still cannot approve on other projects

#### Scenario: Client limited to their projects
- **WHEN** a client lists projects
- **THEN** only projects they have been added to are returned, and any other project id answers 404

### Requirement: Owners are protected
The system SHALL keep at least one owner in every workspace, and SHALL let only an owner make or unmake an owner.

#### Scenario: Last owner
- **WHEN** the only owner tries to change their own role or leave the workspace
- **THEN** the request is refused with a message asking them to name another owner first

#### Scenario: Producer tries to make an owner
- **WHEN** a producer tries to change someone's role to owner
- **THEN** the request is refused with 403

### Requirement: Role changes take effect at once
The system SHALL apply a changed or removed role on the person's very next request, without them signing out.

#### Scenario: Demoted mid-session
- **WHEN** a producer is changed to reviewer while signed in
- **THEN** their next request to edit a project is refused with 403

### Requirement: Know what I can do
The system SHALL let a signed-in person ask which permissions they hold in the active workspace and in a given project, so that clients can hide actions the person cannot take.

#### Scenario: Permission list
- **WHEN** a director asks for their permissions on a project
- **THEN** the response lists exactly the permissions the table gives a director there

### Requirement: Solo mode hides team features
The system SHALL treat a workspace with one member and no pending invitations as solo, and SHALL not show team-only screens or columns (members, roles, spend by person, assignees) in solo mode. Inviting the first person SHALL switch the workspace to team mode with all existing work kept.

#### Scenario: Solo maker
- **WHEN** a solo owner opens the app
- **THEN** there is no Team or Spend-by-person entry, only an "Invite people" action in settings

#### Scenario: Becoming a team
- **WHEN** the solo owner creates their first invitation
- **THEN** the workspace is in team mode and every existing project, asset and job is unchanged
