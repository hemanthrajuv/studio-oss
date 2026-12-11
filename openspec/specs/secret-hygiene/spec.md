# secret-hygiene Specification

## Purpose

Keeps provider keys, tokens, signing keys and other secrets out of everything a model sees and everything Studio stores about agent runs.

## Requirements

### Requirement: Secrets never enter prompts
The system SHALL refuse to send a model call whose instructions, content or attachments' text contain a known secret value or a credential pattern, recording the refusal without the secret.

#### Scenario: Key pasted into notes
- **WHEN** a member pastes a provider key into project notes and the critique job would send those notes
- **THEN** the model call is refused with "secret in prompt", the job fails with that reason, and no record holds the key

### Requirement: Stored agent records are redacted
The system SHALL redact secret values and credential patterns from trace spans, agent audit rows, job events, error messages and logs before they are written.

#### Scenario: Token in a tool argument
- **WHEN** an MCP client sends a tool call whose arguments include a Studio token
- **THEN** the audit row and the trace show the token as redacted

### Requirement: Secret registry
The system SHALL keep a registry of the secret values it holds at run time (provider keys, token values seen in a request, the signing key, storage credentials) and the credential patterns it recognises, used by both the prompt refusal and the redaction.

#### Scenario: New provider key
- **WHEN** a workspace saves a new provider key
- **THEN** that key's value is redacted from records written after the save
