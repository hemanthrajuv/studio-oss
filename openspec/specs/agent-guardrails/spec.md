# agent-guardrails Specification

## Purpose

Bounds what agents can do over time and money, records everything they do, and lets an owner stop them at once.

## Requirements

### Requirement: Rate limits per token and agent
The system SHALL limit agent calls per minute for each API token, each person's copilot and each agent kind, with defaults an owner can change, and SHALL refuse calls over the limit with a retry time.

#### Scenario: Token over its rate
- **WHEN** an MCP token makes its 61st call within a minute against a limit of 60
- **THEN** the call is refused with "rate limited" and the seconds to wait, and the refusal is logged

### Requirement: Daily spend limits per token and agent
The system SHALL refuse an agent's approval of a quote that would take that token's or agent's approved spend for the day past its limit.

#### Scenario: Spend cap reached
- **WHEN** a token with a 20 USD daily limit has approved 18 USD today and approves a 5 USD quote
- **THEN** the approval is refused naming the limit, the amount used and the amount asked

### Requirement: Audit log of agent actions
The system SHALL append one record per agent action (tool call, proposal, confirmation, dismissal, refusal, fetch, limit or kill-switch refusal) with the agent, the person, the token if any, the tool, redacted arguments, the decision and a link to the trace, and SHALL let owners filter and export it.

#### Scenario: Investigate a token
- **WHEN** an owner filters the audit log by a token
- **THEN** every action that token took is listed with its decision and links to traces

#### Scenario: Records cannot be changed
- **WHEN** anyone tries to edit or delete an audit record
- **THEN** the change is refused

### Requirement: Kill switch
The system SHALL let an owner pause one agent or all agents for the workspace, and an operator pause all agents for the instance; paused agents refuse new calls, running agent jobs stop before their next model or tool call, and nothing else in Studio stops.

#### Scenario: Pause all agents
- **WHEN** an owner pauses all agents while a research job and a copilot reply are running
- **THEN** both stop before their next model call, new copilot and MCP calls are refused with "agents paused", and buttons that do not use agents keep working
