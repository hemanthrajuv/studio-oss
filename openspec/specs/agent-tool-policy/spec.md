# agent-tool-policy Specification

## Purpose

Gives every agent in Studio only the tools it needs and makes sure no agent changes anything without a person agreeing to that change.

## Requirements

### Requirement: Tool allowlist per agent
The system SHALL keep, for every agent (copilot, MCP, critique and writing jobs, pattern suggestions, research, workflow judge and drafting, eval and arena judges), a list of the tools and fetch profiles it may use, and SHALL refuse and log any other tool call.

#### Scenario: Critique tries a tool
- **WHEN** a recorded critique answer asks to call a project-update tool
- **THEN** the call is refused because the critique agent has no tools, and the refusal is logged

#### Scenario: Unknown agent
- **WHEN** code starts a model call under an agent name that has no policy
- **THEN** the call is refused before any model is reached

### Requirement: Writes are proposals a person confirms
The system SHALL let in-app agents only propose writes; each proposed write SHALL run only after the person it acts for confirms that specific proposal, and SHALL run with that person's permissions.

#### Scenario: Copilot proposes a change
- **WHEN** the copilot proposes moving a task
- **THEN** nothing changes until the person confirms that proposal, and a refusal by permission is shown instead of a change

### Requirement: MCP writes are confirmable by the person's client
The system SHALL mark every MCP tool that changes data as not read-only, and every tool that approves, rejects or spends as destructive, so the person's client asks them before each call; spending SHALL still need a separate approval of its quote by a token holding the generate scope.

#### Scenario: Write tool annotations
- **WHEN** an MCP client lists Studio's tools
- **THEN** every write tool is marked not read-only and approval and spending tools are marked destructive

### Requirement: A workflow run's start confirms its step writes
The system SHALL treat the person's start of a workflow run, with its quote and budget, as the confirmation for the draft versions its steps write, and SHALL refuse any step action outside the template's step kinds, including approvals, deletions and spending beyond the budget.

#### Scenario: Draft run tries to approve
- **WHEN** a model inside a draft-mode run produces output asking to approve the script
- **THEN** no approval happens, the run continues with draft versions only, and the attempt is logged
