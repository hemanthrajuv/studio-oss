# api-tokens Specification

## Purpose

Lets a person create, test and revoke scoped tokens for Claude and other API clients, so outside tools act as that person with equal or narrower rights and can be cut off at once.

## Requirements

### Requirement: Create a named, scoped token
The system SHALL let a member create a token with a name, one or more scopes (read, write, generate, review) and optionally one project, show its value once, and store only a hash of it.

#### Scenario: New token
- **WHEN** a maker creates "Claude laptop" with read and write scopes
- **THEN** the token value is shown once with the connect snippet, and later views show only its name, scopes, prefix, created and last-used times

### Requirement: Never more than the owner
The system SHALL allow a token request only when both the owner's current role on the target and the token's scopes and project allow it; a change to the owner's role or membership applies on the next request.

#### Scenario: Scope narrower than role
- **WHEN** a director's read-only token calls an endpoint that changes a shot
- **THEN** the request is refused with 403 naming the missing scope

#### Scenario: Owner demoted
- **WHEN** a token's owner is changed from director to reviewer
- **THEN** the token's next request can no longer do what a director could

#### Scenario: Project-bound token
- **WHEN** a token bound to project A requests project B
- **THEN** the system answers 404

### Requirement: Revoke at once
The system SHALL let the owner revoke their token, and a workspace owner revoke any token in the workspace, effective on the next request; removing a member revokes their tokens.

#### Scenario: Revoke
- **WHEN** the owner revokes "Claude laptop"
- **THEN** the next call with it answers 401

### Requirement: Connection test
The system SHALL offer a connection test that, called with a token, reports the owner, workspace, scopes, project binding and the number of tools available, or a clear reason it failed.

#### Scenario: Test from settings
- **WHEN** a maker presses "Test connection" after adding the snippet to Claude
- **THEN** the page shows the last successful call from that token, or "no call yet" with what to check

### Requirement: One-snippet connect
The system SHALL show, on token creation, a ready-to-paste snippet for Claude Code and a JSON block for Claude Desktop, holding this instance's MCP address and the new token.

#### Scenario: Copy the snippet
- **WHEN** a maker copies the Claude Code snippet into a terminal
- **THEN** Claude lists the Studio tools without further setup

### Requirement: Tokens do not bypass request protections meant for browsers
The system SHALL accept tokens only in the Authorization header, never from cookies or URLs, and SHALL not treat a token request as a browser session.

#### Scenario: Token in the query string
- **WHEN** a token is sent as a URL parameter
- **THEN** the request is treated as unauthenticated
