# blender-blocking Specification

## Purpose

Lets a director see a shot's staging before generating it: a language model writes a Blender script
from the shot plan, the server runs it in a sandbox, and the render becomes a reference for the shot.

## Requirements

### Requirement: Script from the shot plan
The system SHALL draft a Blender Python script from a shot's plan (size, angle, lens, move, seconds, action, characters, location) and keep the script with the run.

#### Scenario: Draft blocking
- **WHEN** a director asks for blocking of 12B
- **THEN** a script is drafted and stored, and the run shows it before or while it renders

### Requirement: Runs in a sandbox
The system SHALL run blocking scripts only in an isolated sandbox with no network, a read-only system, a private output folder, and limits on time, memory and CPU, and SHALL refuse scripts that import modules outside the allowed list.

#### Scenario: Forbidden import
- **WHEN** a drafted script imports a networking or process module
- **THEN** it is refused before running, with the import named

#### Scenario: Time limit
- **WHEN** a script runs past the time limit
- **THEN** the sandbox is stopped and the run fails with "timed out"

### Requirement: Render becomes a shot reference
The system SHALL store the blocking render (a still, or a short animatic when the shot has a move) and attach it to the shot as a reference with role composition, linked to its script.

#### Scenario: Attach
- **WHEN** a blocking render finishes for 12B
- **THEN** 12B's references include it with role composition and its lineage shows the script

### Requirement: Edit and re-run
The system SHALL let a person edit the script by hand or ask for a revision with a note, keeping every script version and render.

#### Scenario: Move the camera
- **WHEN** a director asks "camera lower, at hip height" and re-runs
- **THEN** script version 2 and its render are stored and version 1 is kept
