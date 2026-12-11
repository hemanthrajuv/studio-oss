# mcp-server Specification

## Purpose

Lets a person connect Claude, or any MCP client, to Studio and run a project by conversation, with tools that are exactly the public API, the person's own permissions, quotes before spending and a record of every call.

## Requirements

### Requirement: MCP endpoint with token authentication
The system SHALL serve an MCP endpoint that accepts only requests carrying a valid API token and acts as that token's owner within the token's scopes.

#### Scenario: Valid token
- **WHEN** Claude connects with a valid token
- **THEN** it can list tools and call them as the token's owner

#### Scenario: Revoked token
- **WHEN** a revoked or unknown token is used
- **THEN** the endpoint answers 401 and no tool runs

### Requirement: Tools for running a project
The system SHALL offer tools to list and open projects and see what is next, read and revise the script, read and edit shots, quote and start generation, approve or reject outputs, and comment, and SHALL add export and workflow tools when those operations exist.

#### Scenario: Make a film by talking
- **WHEN** a person asks Claude to start a project from an idea and draft the script
- **THEN** Claude creates the project and starts the script draft through tools, and both appear in the app as if done with the buttons

### Requirement: Tools are public API operations
The system SHALL bind every MCP tool to one public API operation with the same inputs, outputs, permission checks, gates and caps; there SHALL be no tool that reaches data or actions the API does not offer.

#### Scenario: Permission denied
- **WHEN** a token owned by an artist calls the approve tool
- **THEN** the tool returns the same forbidden error the API returns, naming the permission

#### Scenario: Gate blocked
- **WHEN** the animate tool is called for an unsigned keyframe
- **THEN** the tool returns the gate, the keyframe version and the approver it waits for

### Requirement: Spending needs a quote and a yes
The system SHALL make spending tools return a quote first and start paid work only through a separate approval tool call for that quote, which is marked as spending so the MCP client can ask the person; tokens without the generate scope cannot approve.

#### Scenario: Generate through Claude
- **WHEN** Claude calls the generate tool for a final keyframe
- **THEN** it receives a quote id, price and GPU time, and nothing runs until the approval tool is called with that quote

#### Scenario: Read-only token
- **WHEN** a token without the generate scope calls the approval tool
- **THEN** the call is refused and nothing runs

### Requirement: Every call is attributed
The system SHALL record every MCP tool call with the token, its owner, the tool, the inputs and the result, and SHALL show changes in the activity log as done by the owner via Claude (MCP) with the token's name.

#### Scenario: Activity entry
- **WHEN** a script revision is started over MCP with the token "Claude laptop"
- **THEN** the activity log shows the owner, "via MCP (Claude laptop)", and the revision
