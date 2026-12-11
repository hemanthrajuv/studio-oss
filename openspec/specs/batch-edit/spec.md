# batch-edit Specification

## Purpose

Applies one written instruction to several images at once, each as its own traced edit, so a change
like "logo on the jacket" is made once instead of image by image, and every original is kept.

## Requirements

### Requirement: One instruction, many images
The system SHALL let a person select one or more keyframes and give one instruction, quote the edits with the project's image edit model, and after a yes run one job per image.

#### Scenario: Logo on five frames
- **WHEN** an artist selects five keyframes and asks "add the Viola logo on the jacket's left chest"
- **THEN** one quote covers five edits, and after a yes five jobs run, one per keyframe

#### Scenario: Batch of one
- **WHEN** a director chooses "edit instead of re-render" on one keyframe
- **THEN** it runs as a batch of one with the same rules

### Requirement: Edits keep everything else
The system SHALL send each edit as "change only" the instruction and "keep everything else", with the original image as the source, and record the instruction and the wording sent.

#### Scenario: Wording sent
- **WHEN** an edit runs
- **THEN** its lineage shows the instruction as typed and the full edit prompt as sent

### Requirement: Before and after kept
The system SHALL store each edited image as a new keyframe derived from its original, never replacing the original, and show the two together.

#### Scenario: Compare
- **WHEN** an edit finishes
- **THEN** the original and the edit are shown before and after, and the original is still a version of the shot

### Requirement: Items succeed or fail on their own
The system SHALL report each image of a batch separately, so one failure does not stop or undo the others, and let a failed item be retried alone.

#### Scenario: One fails
- **WHEN** one of five edits fails at the provider
- **THEN** four edits are stored, the failed one shows its real error, and retrying it runs only that image
