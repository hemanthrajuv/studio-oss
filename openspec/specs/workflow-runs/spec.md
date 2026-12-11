# workflow-runs Specification

## Purpose

Runs a workflow template version on a project, either with a human approving each gate or with an LLM judge sending weak work back, always inside caps on rounds and money and with every step traced.

## Requirements

### Requirement: Start a run on a project
The system SHALL let a person with the run permission start a run of a chosen template version on a project in reviewed or draft mode, and SHALL pin the run to that template version.

#### Scenario: Start in reviewed mode
- **WHEN** a producer starts a reviewed run of "House ad pipeline v3" on a project
- **THEN** a run is created on version 3 and its first ready step starts

#### Scenario: Template changes during a run
- **WHEN** the template gets a version 4 while the run is going
- **THEN** the run keeps using version 3

### Requirement: Steps produce normal versioned outputs
The system SHALL execute each step through the same actions and permissions as the matching buttons, so every output is a normal append-only version recording the run, step, round, prompt version and model that made it.

#### Scenario: Script step output
- **WHEN** the script step finishes
- **THEN** a new script version exists on the project, labelled with the run and step, and its lineage names the prompt version and model used

#### Scenario: Run cannot exceed the starter's rights
- **WHEN** a run reaches a step whose action the person who started it may not perform
- **THEN** the step fails with a permission error and the run pauses

### Requirement: Reviewed mode waits at human gates
In reviewed mode the system SHALL pause after each step with a human or judge gate until that step's output version is approved through the project's normal gate, showing any judge score as advice only, and SHALL continue with the approved version.

#### Scenario: Approval resumes the run
- **WHEN** the director approves the script version the run produced at Gate B
- **THEN** the run continues with the next step using that approved version

#### Scenario: Note instead of approval
- **WHEN** the approver leaves a note that creates a new script version and approves that one
- **THEN** the run continues with the newly approved version

### Requirement: Draft mode judge loop
In draft mode the system SHALL score each judge-gated step's output against its rubric, record the score and reasons, and when the score is below the pass score send the step back for a revised round with the judge's notes as input.

#### Scenario: Weak draft sent back
- **WHEN** the judge scores a premise 0.52 against a pass score of 0.7
- **THEN** a second round of the premise step runs with the judge's notes and both rounds stay visible

#### Scenario: Passing draft moves on
- **WHEN** the judge scores the second round 0.81
- **THEN** that version is marked judge-passed and the next step starts

#### Scenario: Human gate with no rubric in draft mode
- **WHEN** a draft run reaches a human-gated step that has no rubric
- **THEN** the run pauses for a human approval instead of passing the step unchecked

### Requirement: Round cap
The system SHALL stop revising a step when it reaches the run's maximum rounds per step, mark the best-scoring version as needing a look, and pause the run for a human.

#### Scenario: Cap reached
- **WHEN** a step scores below the pass score in all 3 allowed rounds
- **THEN** the run pauses with "round cap reached", and the highest-scoring round is shown for a human decision

### Requirement: Budget approved with a quote
The system SHALL quote the run's maximum spend before a run that contains paid steps starts, require an explicit yes to a budget cap, and never let the run's recorded spend pass that cap.

#### Scenario: Quote before start
- **WHEN** a person starts a draft run containing a paid keyframe step
- **THEN** a quote with the per-step estimates and the total at the round cap is shown and the run starts only after they accept a budget

#### Scenario: Step would pass the budget
- **WHEN** the next paid step's quote is larger than the budget left
- **THEN** the step does not start and the run pauses asking for a yes to raise the budget or to stop

### Requirement: Pause, resume and cancel
The system SHALL let the person who started the run, or a workflow manager, pause, resume or cancel it; cancelling SHALL cancel its running jobs and keep every output already made.

#### Scenario: Cancel mid-step
- **WHEN** a run is cancelled while its keyframe step is generating
- **THEN** the generation job is cancelled, the run is cancelled, and earlier outputs remain on the project

#### Scenario: Restart survives
- **WHEN** the app restarts while a run is waiting or running
- **THEN** the run continues from its last finished step without repeating it

### Requirement: Run record
The system SHALL show for each run its mode, template version, state, each step's rounds with state, judge score and reasons, time, cost, the trace of each round, and the total spend against the budget.

#### Scenario: Open a run
- **WHEN** a project member opens a finished draft run
- **THEN** they see every step and round with score, reasons, cost and a link to its trace and output version

#### Scenario: Another company's run
- **WHEN** a person asks for a run of another company's project
- **THEN** the system answers 404
