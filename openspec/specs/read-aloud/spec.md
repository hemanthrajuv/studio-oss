# read-aloud Specification

## Purpose

Lets a person listen to any premise, script or critique, following along as the current line is highlighted,
at the speed they last chose, without voicing the same paragraph twice.

## Requirements

### Requirement: Listen to a document
The system SHALL read a document aloud paragraph by paragraph in reading order, starting from the paragraph the listener chooses, and SHALL highlight the paragraph being read and keep it in view.

#### Scenario: Start mid-document
- **WHEN** a writer presses Listen on scene 4 of a script
- **THEN** reading starts at scene 4, the current paragraph is highlighted, and the view follows it

#### Scenario: Pause and resume
- **WHEN** the writer pauses and then resumes
- **THEN** reading continues from the paragraph where it paused

### Requirement: Remembered speed
The system SHALL let a person set the reading speed between 0.5× and 2× and SHALL use their last chosen speed the next time they listen, on any device.

#### Scenario: Speed remembered
- **WHEN** a writer sets 1.3× and listens to another document the next day
- **THEN** reading starts at 1.3×

### Requirement: Voice source
The system SHALL voice paragraphs with the workspace's configured voice server when one is set, and with the browser's built-in speech otherwise, so listening works with no setup.

#### Scenario: No voice server
- **WHEN** no voice server is configured
- **THEN** reading uses the browser's speech and no server job is started

#### Scenario: Voice server unavailable
- **WHEN** the configured voice server fails
- **THEN** the player says so and offers the browser voice

### Requirement: Voiced paragraphs are cached
The system SHALL voice server paragraphs ahead of the listener in small batches and SHALL cache each voiced paragraph by voice and exact text, so an unchanged paragraph is never voiced twice.

#### Scenario: Second listen
- **WHEN** a writer listens again to a script where only one paragraph changed
- **THEN** only that paragraph is voiced again and the others play from the cache

### Requirement: One reading at a time
The system SHALL stop a person's current server reading when they start another, keeping what was already voiced.

#### Scenario: Switch documents
- **WHEN** a writer starts listening to the critique while the script is being read
- **THEN** the script reading stops and its voiced paragraphs stay cached

### Requirement: Guests hear only what they can read
The system SHALL let a client listen only to documents shared with them.

#### Scenario: Shared version
- **WHEN** a client listens to a shared script version
- **THEN** it is read aloud, and a request to read an unshared version answers 404
