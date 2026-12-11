# video-takes Specification

## Purpose

Animates a shot's chosen keyframe as two takes at once, so the director can keep the better seconds of
each or the better whole take instead of paying for re-roll after re-roll.

## Requirements

### Requirement: Animate a keyframe as a pair
The system SHALL generate takes from a shot's chosen keyframe two at a time (take A and take B, different seeds) under one quote, using the shot's motion prompt, chips, shot references and the video draft or final model.

#### Scenario: Quote a pair
- **WHEN** a director asks to animate 12B's chosen keyframe with the final video model
- **THEN** one quote covers two takes, and after a yes takes A and B are generated with different seeds

#### Scenario: No chosen keyframe
- **WHEN** a pair is requested for a shot with no chosen keyframe
- **THEN** the request is refused with "choose a keyframe first"

### Requirement: Single check before animating
The system SHALL decide whether a keyframe may be animated through one check that, in this change, requires it to be the shot's chosen keyframe, and that later approval rules extend.

#### Scenario: Not the chosen keyframe
- **WHEN** a pair is requested from a keyframe that is not the shot's chosen one
- **THEN** the request is refused, saying which keyframe is chosen

### Requirement: Pair type from the shot
The system SHALL treat a pair by the shot's pair type: for cut inside, the director keeps a time range from each take as selects in order; for take whole, the director keeps one whole take.

#### Scenario: Cut inside
- **WHEN** a director keeps 0.0–2.4 s of take A and 2.1–4.0 s of take B for a cut-inside shot
- **THEN** the pair's selects are stored in that order with a total of 4.3 s, and the source takes are unchanged

#### Scenario: Take whole
- **WHEN** a director keeps take B of a take-whole shot
- **THEN** take B becomes the shot's chosen take and take A is kept, not chosen

### Requirement: Side by side
The system SHALL play the two takes of a pair side by side with linked play, pause and scrub.

#### Scenario: Scrub both
- **WHEN** a director scrubs to 1.5 s on take A
- **THEN** take B shows 1.5 s too

### Requirement: Lineage on every take
The system SHALL store with each take the keyframe it started from, the motion prompt as typed and as sent with sourced parts, chips, references, model, provider, seed, settings, length, quote and run, and link it to the take it was derived from.

#### Scenario: Open a take's lineage
- **WHEN** a person opens take B of 12B
- **THEN** its start keyframe, prompt parts, references, model, seed and quote are shown

### Requirement: Start from the previous shot's last frame
The system SHALL, for a shot whose keyframe origin is the previous shot's last frame, extract the last frame of the previous shot's chosen take as a keyframe of this shot, linked to that take.

#### Scenario: Continue from 12A
- **WHEN** 12B's origin is previous last frame and 12A has a chosen take
- **THEN** a keyframe for 12B is made from 12A's final frame with relation last frame, at no generation cost

### Requirement: The shot's chosen take
The system SHALL let a person with edit rights mark a pair's selects or one take as the shot's chosen take, shown on the storyboard card.

#### Scenario: Storyboard update
- **WHEN** a director chooses the selects of 12B's pair
- **THEN** the storyboard card for 12B shows the chosen take and the number of takes
