# character-locks Specification

## Purpose

Fixes how a character looks as a written descriptor plus a reference plate, versioned, and proves the
lock holds by a set of test images before shots rely on it.

## Requirements

### Requirement: A lock is a descriptor plus a plate
The system SHALL store a character lock version as a written descriptor and one reference plate image, record the card version it was based on, and never change a lock version after it is created.

#### Scenario: Create a lock version
- **WHEN** a director saves a descriptor and picks a kept picture as the plate for "Nell"
- **THEN** lock version 1 is created in testing, prefilled from the approved card's Look section if the descriptor was left empty

#### Scenario: Edit a lock
- **WHEN** a director changes the descriptor of a lock version
- **THEN** a new lock version is created and the earlier one is kept unchanged

### Requirement: Test set must pass
The system SHALL give each lock version a test set (by default: front close-up, three-quarter medium, profile, full figure in motion, wide with a small face) and SHALL mark the lock held only when every test has an image marked pass.

#### Scenario: All tests pass
- **WHEN** an approver marks the fifth and last test image pass
- **THEN** the lock version is held and becomes the character's current lock

#### Scenario: One test fails
- **WHEN** any test image is marked fail with a note
- **THEN** the lock version is not held and the note is shown on the lock

### Requirement: Test images can be added by hand
The system SHALL accept an uploaded image for any test in a lock's test set and record whether it was uploaded or generated.

#### Scenario: Upload a test image
- **WHEN** a director uploads an image for the profile test
- **THEN** the test shows the image waiting for a verdict, marked "uploaded"

### Requirement: The held lock is used word for word
The system SHALL expose the held lock's descriptor exactly as written and its plate for use in prompts and references, and SHALL mark the older lock superseded when a newer version is held.

#### Scenario: New lock held
- **WHEN** lock version 2 of "Nell" is held while version 1 was held
- **THEN** version 1 is marked superseded and anything that used it can be found by lock version
