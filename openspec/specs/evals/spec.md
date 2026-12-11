# evals Specification

## Purpose

Says what "good" means as versioned rubrics, replays fixed test cases against a candidate prompt and the live one before anything goes live, and measures how often the AI judge agrees with people.

## Requirements

### Requirement: Versioned rubrics
The system SHALL keep rubrics as named, versioned sets of criteria, each with a key, how to judge it, a weight and whether it is critical, plus the kinds of output the rubric applies to and a pass threshold. Edits create a new version.

#### Scenario: Add a criterion
- **WHEN** a lead adds "names the gaze target" to the keyframe rubric
- **THEN** a new rubric version exists with that criterion marked new, and the earlier version is kept

#### Scenario: Shipped rubric
- **WHEN** a lead opens the keyframe rubric in a new workspace
- **THEN** it shows the library's versions, read-only, and editing it creates the company's own next version

### Requirement: Eval sets of saved cases
The system SHALL let a lead keep eval sets: fixed lists of saved cases, each holding the inputs needed to run a prompt (shot card, variables, references) and optionally a human verdict, and SHALL let a reviewer save an existing output's inputs as a case.

#### Scenario: Save a case from a take
- **WHEN** a lead saves a rejected take's inputs to the "close-ups" eval set
- **THEN** the set gains a case with those inputs and the human verdict "rejected"

#### Scenario: Shipped eval set
- **WHEN** a lead picks an eval set that ships in the library
- **THEN** it can be run like the company's own sets but its cases cannot be edited in the app

### Requirement: Eval run compares candidate with live
The system SHALL run a candidate prompt version and the prompt's live version on every case of a chosen eval set, judge each output against one rubric version, and keep per case and per criterion scores, the mean score of each version, cases passed and the run's cost.

#### Scenario: Run an eval
- **WHEN** a lead runs candidate v7 against live v6 on 40 cases with keyframe rubric v4
- **THEN** the run shows each version's mean score, cases passed out of 40, scores by criterion, and cost

### Requirement: Winning rule
The system SHALL mark an eval run as won when the candidate's mean score is higher than the live version's and it passes at least as many cases; otherwise lost. The result is kept with the candidate version.

#### Scenario: Higher mean, fewer passes
- **WHEN** the candidate's mean is higher but it passes fewer cases than live
- **THEN** the run is lost and the candidate cannot be promoted on it

### Requirement: Quote before an eval that spends
The system SHALL quote an eval run before it starts, from the generation estimates and judge calls it needs, and SHALL not start a run that spends on paid generation without an explicit yes.

#### Scenario: Paid image model
- **WHEN** a lead starts an eval whose prompt generates on a paid model
- **THEN** a quote is shown and nothing runs until the lead says yes

#### Scenario: Local model
- **WHEN** the eval uses only local generation
- **THEN** the quote shows estimated GPU time and no money, and a yes still starts it

### Requirement: Judge agreement
The system SHALL show, per rubric, how often the judge's pass or fail matches the human verdict on outputs that have both.

#### Scenario: Agreement shown
- **WHEN** 50 outputs have both a check result and a human verdict under the keyframe rubric and 41 match
- **THEN** the rubric shows the judge agrees with people 82% of the time

### Requirement: Checks use the live rubric version
The system SHALL make automatic checks and workflow judges score against the company's live version of the rubric for the output kind, recording that version on each result.

#### Scenario: Rubric updated
- **WHEN** keyframe rubric v5 becomes live
- **THEN** new automatic checks use v5 and earlier results still show v4
