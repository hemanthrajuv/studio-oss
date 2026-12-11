# region-edit Specification

## Purpose

Fixes one region or one stretch of seconds inside a take without generating a whole new take, where a
model can do it, keeping the original.

## Requirements

### Requirement: Offered only where supported
The system SHALL offer region edit on a take only when the project's region edit model supports the requested kind (area mask, time range, or both), and SHALL say why it is not offered otherwise.

#### Scenario: No model supports it
- **WHEN** no available model supports time-range edits
- **THEN** the region edit tool is shown disabled with "no model here can edit part of a clip"

### Requirement: Mark the region and say the fix
The system SHALL let a person mark an area on a frame and/or a time range on the take and write the fix, and quote it like any paid run.

#### Scenario: Fix a hand
- **WHEN** an editor masks the left hand from 1.0–1.6 s and writes "five fingers, gloved"
- **THEN** a quote is shown for one region edit of that range

### Requirement: Original kept
The system SHALL store the result as a new take derived from the original with the mask, range and instruction in its lineage, leaving the original unchanged.

#### Scenario: After the edit
- **WHEN** the region edit finishes
- **THEN** the new take is listed after the original with relation region edit and both can be played
