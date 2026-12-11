# auto-checks Specification

## Purpose

Catches obvious failures in new keyframes and takes before a person looks, by scoring a frame grid against a rubric with an AI judge, while leaving every decision to people.

## Requirements

### Requirement: Every new output is checked
The system SHALL run an automatic check on each new keyframe or take version when automatic checks are on for its project (on by default), without spending on generation.

#### Scenario: New take
- **WHEN** a take finishes generating in a project with checks on
- **THEN** a check is queued for it and its result appears on the take when done

#### Scenario: Checks off
- **WHEN** checks are turned off for a project
- **THEN** new outputs there are not checked, and a person can still run a check on one output by hand

### Requirement: Frame grid
The system SHALL judge a video take from a grid of frames sampled evenly across it, each labelled with its time, and a keyframe from the image itself; the grid is stored with the result.

#### Scenario: Five-second take
- **WHEN** a five-second take is checked
- **THEN** the judge sees a grid of evenly spaced frames with their times, and the grid can be opened from the result

### Requirement: Rubric judge
The system SHALL score the output against the rubric for its kind, per criterion, and record the rubric and its version, the judge model, each criterion's score and note, the overall score and whether it passes the rubric's threshold.

#### Scenario: Gaze criterion fails
- **WHEN** the judge finds the person looking into the lens
- **THEN** the result shows the gaze criterion failed with a note, the overall score, and "likely fails"

### Requirement: Usable spans
The system SHALL report, for a video take, the time ranges in which no frame fails a critical criterion.

#### Scenario: Face morph at the end
- **WHEN** frames from 3.5 s onward show a face morph
- **THEN** the result lists 0.0–3.5 s as usable

### Requirement: Checks never decide
The system SHALL never approve or reject an output from a check; a failing output is labelled "likely fails" and placed first in the review queue for a person to decide.

#### Scenario: Failing check
- **WHEN** a check fails a take
- **THEN** the take still has no verdict until a person gives one

### Requirement: Check errors are visible
The system SHALL show a check that could not run as "check failed" with the real error, and SHALL let a person re-run it.

#### Scenario: Judge unavailable
- **WHEN** the judge model call fails on every attempt
- **THEN** the take shows "check failed" with the error and a re-run action, and review is not blocked
