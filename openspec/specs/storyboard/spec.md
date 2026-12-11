# storyboard Specification

## Purpose

Shows the whole film as storyboard cards, one per shot in film order, so a director sees status,
frames and chosen takes at a glance and reorders shots by dragging.

## Requirements

### Requirement: One card per shot in film order
The system SHALL show every active shot of a project as a card grouped by scene in film order, with its code, action, seconds, status and needs-a-look marker.

#### Scenario: Open the storyboard
- **WHEN** a maker opens the storyboard of a project with 35 shots
- **THEN** 35 cards are shown grouped by scene in order, each with code, action, seconds and status

### Requirement: Keyframe slot
The system SHALL give each card a keyframe slot that shows the shot's chosen keyframe when one exists, otherwise an uploaded board frame (sketch), otherwise an empty slot.

#### Scenario: Upload a sketch
- **WHEN** a director uploads a sketch into an empty slot
- **THEN** the card shows the sketch marked as a board frame and the upload is kept in the shot's history

### Requirement: Card shows the chosen take
The system SHALL show on the card the shot's chosen take when one exists, with the number of takes.

#### Scenario: Shot with takes
- **WHEN** a shot has three takes and one is chosen
- **THEN** its card shows the chosen take's still and "3 takes"

### Requirement: Reorder by drag
The system SHALL let a person with edit rights reorder shots within a scene and reorder scenes as blocks by dragging, record each reorder in the shots' history, and keep shot codes unchanged.

#### Scenario: Drag a shot
- **WHEN** a director drags 12C before 12A
- **THEN** film order becomes 12C, 12A, 12B for every viewer and each moved shot gains a revision

#### Scenario: No edit rights
- **WHEN** a reviewer tries to reorder shots
- **THEN** the drag handles are not shown and a direct API call is refused with 403
