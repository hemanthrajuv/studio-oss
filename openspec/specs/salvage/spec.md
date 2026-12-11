# salvage Specification

## Purpose

Offers cheaper fixes for a take that is not good enough, in a set order from free to paid, so a few bad
seconds or a wrong framing does not cost a whole new take.

## Requirements

### Requirement: Salvage menu in ladder order
The system SHALL offer, on any take that is not approved, the salvage options retrim, punch-in, flip, insert, re-seed from the last good frame and re-roll, in the order of the installed salvage-ladder pack or, when none is installed, in that default order, each with its cost.

#### Scenario: Default order
- **WHEN** a director opens salvage on a take with no salvage-ladder pack installed
- **THEN** the options are listed retrim, punch-in, flip, insert, re-seed, re-roll, with free options marked free

#### Scenario: Pack order
- **WHEN** an installed salvage-ladder pack puts punch-in before retrim
- **THEN** the menu follows the pack and names it as the source

### Requirement: Free rungs run without a quote
The system SHALL run retrim, punch-in and flip on the server without a model call or quote, producing a new take derived from the original.

#### Scenario: Retrim
- **WHEN** an editor retrims a take to 0.8–3.2 s
- **THEN** a new take of 2.4 s is stored, derived from the original by retrim, and the original is unchanged

#### Scenario: Punch-in
- **WHEN** an editor punches in 1.3× centred on the face
- **THEN** a new take is stored with the crop recorded, and a warning shows if the result falls below the delivery resolution

### Requirement: Flip blocked where it breaks continuity
The system SHALL block flip when the shot shows text or lettering, when a character in it has a held lock listing a one-sided feature, or when flipping would reverse the shot's screen direction against the neighbouring shots, and SHALL say which rule blocked it.

#### Scenario: Lettering in frame
- **WHEN** flip is chosen on a shot marked as showing text
- **THEN** flip is refused with "text would read backwards"

#### Scenario: Screen direction
- **WHEN** the shots before and after run left to right and this shot runs left to right
- **THEN** flip is refused with "breaks screen direction with 12A and 12C"

### Requirement: Insert covers bad seconds
The system SHALL let a person cover a time range of a take with an insert shot, creating a new planned shot linked to the take and placed next to its shot in the shot list.

#### Scenario: Insert on the hands
- **WHEN** an editor covers 2.0–2.8 s of 12B with an insert "gloved hand on the lamp"
- **THEN** a new shot 12B-insert is added after 12B, linked to the take and the covered range

### Requirement: Paid rungs use the quote path
The system SHALL quote re-seed and re-roll like any paid run; re-seed starts from a chosen frame of the take.

#### Scenario: Re-seed from a good frame
- **WHEN** a director re-seeds from the frame at 1.9 s
- **THEN** the frame becomes a keyframe linked to the take, a pair is quoted from it, and it runs after a yes

### Requirement: The saving rung is recorded
The system SHALL record which salvage option produced each derived take, so the number of re-rolls per approved shot can be counted.

#### Scenario: Count
- **WHEN** a take saved by punch-in is later chosen
- **THEN** the shot records it was saved by punch-in with zero re-rolls
