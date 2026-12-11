# model-gateway Specification

## Purpose

Gives every feature one way to call a language model, so the model source can be swapped and every call's cost, time and outcome is recorded.

## Requirements

### Requirement: One entry point for model calls
The system SHALL route every language-model call through one gateway that takes a system prompt, a task prompt, a model name and an optional output schema, and returns text or structured output.

#### Scenario: Structured output
- **WHEN** a feature asks for output matching a schema
- **THEN** the gateway returns data that matches the schema or fails the call with a clear error

### Requirement: Swappable model source
The system SHALL support a local command-line model source, an API-key source, and a fake source, chosen by configuration; the API-key source is used when a key is configured.

#### Scenario: No key configured
- **WHEN** no API key is configured and the command-line tool is signed in
- **THEN** calls use the command-line source

#### Scenario: Tests
- **WHEN** the test suite runs
- **THEN** every model call uses the fake source and no real model is contacted

### Requirement: Every call is recorded
The system SHALL record for each call the feature that made it, the project, the model, input and output size, cost when known, duration and outcome.

#### Scenario: Failed call
- **WHEN** a model call fails
- **THEN** a record is kept with the error and duration

### Requirement: Streaming text
The system SHALL let a caller receive text as it is produced, so long writing can be shown live through job progress.

#### Scenario: Live draft
- **WHEN** a job asks for streamed text
- **THEN** partial text arrives as job progress before the call completes
