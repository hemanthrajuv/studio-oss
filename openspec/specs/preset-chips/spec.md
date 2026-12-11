# preset-chips Specification

## Purpose

Lets a director click lens, framing, angle, move and light chips that add tested prompt text from
installed packs, with the text and its source always visible.

## Requirements

### Requirement: Chips come from installed packs
The system SHALL build the chip list from the preset entries of installed packs, grouped by size, angle, lens, move and light, each with its label, prompt text, a one-line why, source and pack version.

#### Scenario: No packs
- **WHEN** no pack with presets is installed
- **THEN** the chip area says no presets are installed and generation still works

#### Scenario: Invalid entry
- **WHEN** a pack entry lacks prompt text or a source
- **THEN** it is skipped with a load warning and the rest of the pack loads

### Requirement: Chip shows its text and source
The system SHALL show, for each chip, the exact text it adds and its source before and after it is chosen.

#### Scenario: Hover a chip
- **WHEN** a director points at the "50 mm" lens chip
- **THEN** its prompt text, why and source are shown

### Requirement: Chips add prompt text
The system SHALL add the chosen chips' text to the prompt as separate parts, allowing one chip per group except light, and record each chip with its pack and version in the keyframe's lineage.

#### Scenario: Replace in group
- **WHEN** a director chooses "close-up" after "medium" in the size group
- **THEN** only the close-up text is in the prompt

### Requirement: Shot plan preselects chips
The system SHALL preselect chips that match the shot's planned size, angle, lens and move.

#### Scenario: Planned 35 mm
- **WHEN** a shot planned at 35 mm opens with a pack offering a 35 mm chip
- **THEN** the 35 mm chip is preselected
