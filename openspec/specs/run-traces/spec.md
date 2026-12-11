# run-traces Specification

## Purpose

Shows what every run actually did, step by step, with the model, prompt version, inputs, outputs, cost and time of each step, so anyone can see why an output came out the way it did and what it cost.

## Requirements

### Requirement: One trace per job
The system SHALL record one trace for every job run, made of steps with a name, a kind (language model, generation, judge, person, other), start time, duration, and, where they apply, model, prompt version, token counts, cost, inputs, outputs and error.

#### Scenario: Keyframe job
- **WHEN** a keyframe job writes a shot card, enhances the prompt, generates an image and is judged
- **THEN** its trace has a step for each, nested under the job, with each step's time and cost and the trace total

#### Scenario: Failed step
- **WHEN** a step fails
- **THEN** the step is marked failed with the real error and the trace shows where the run went wrong

### Requirement: Trace linked from the output
The system SHALL link every keyframe and take to the trace of the job that made it, and SHALL add the automatic check and each human verdict on that output to the same trace as steps.

#### Scenario: Open the full trace
- **WHEN** a director opens a rejected take and follows "Open the full trace"
- **THEN** the trace shows the steps that made the take, the judge step and the rejection with its reason

### Requirement: Flagged steps
The system SHALL mark the step that produced a rejected or check-failed output, and any failed step, so the trace view points to where it went wrong.

#### Scenario: Rejected take
- **WHEN** a take is rejected for looking into the lens
- **THEN** the generation step of its trace carries the flag with the reason

### Requirement: Trace list
The system SHALL list traces the viewer can see, newest first, filterable by project, status and kind, each with title, project, duration, total cost and status.

#### Scenario: Filter failed runs
- **WHEN** a producer filters traces by status failed in one project
- **THEN** only that project's failed runs are listed with their cost and time

### Requirement: Trace access and safety
The system SHALL show traces only to members who can see the project and never to clients, and SHALL never store credentials in a trace; inputs and outputs longer than the inline limit are truncated with the full text available on request.

#### Scenario: Client asks for a trace
- **WHEN** a client member requests a trace of a shared take
- **THEN** the system refuses with 403

#### Scenario: Long input
- **WHEN** a step's input is longer than the inline limit
- **THEN** the trace shows the start of it and a link that loads the full text
