# rejection-patterns Specification

## Purpose

Shows when many rejections share one cause, with examples, and turns a recurring cause into a candidate prompt fix that has to prove itself before it goes live.

## Requirements

### Requirement: Flags cluster by reason and prompt
The system SHALL group every rejection flag of a company into a cluster by its reason and the prompt it was made with, as soon as the flag is created.

#### Scenario: Same cause twice
- **WHEN** two takes made with prompt cards.shot are rejected for "looks at the lens"
- **THEN** both flags are in the same cluster and its count is 2

#### Scenario: No library prompt
- **WHEN** a flagged take used no library prompt
- **THEN** the flag joins the cluster for its reason with no prompt

### Requirement: Cluster view with examples
The system SHALL show each cluster with its reason, prompt, count, its share of the company's rejections in the last 7 days, up to six example outputs and every flag with its note, reviewer, time and links to the output and its trace.

#### Scenario: Open a cluster
- **WHEN** a lead opens the "looks at the lens" cluster
- **THEN** they see example frames, the flags with notes and links, and how many of this week's rejections it accounts for

### Requirement: Suggest a fix
The system SHALL let a person with prompt-edit permission ask for a suggested fix for a cluster: a short explanation and a proposed new text for the cluster's prompt, drawn from the flags' notes and the installed craft packs, naming the pack entries used.

#### Scenario: Suggestion with sources
- **WHEN** a lead asks for a fix on the "looks at the lens" cluster
- **THEN** a suggestion and a proposed prompt text appear, citing the pack entry on naming the gaze target

### Requirement: Candidate from a cluster
The system SHALL create a candidate version of the cluster's prompt from a suggestion when a person with prompt-edit permission asks, linking the version and the cluster to each other; it never becomes live without an eval win.

#### Scenario: Create candidate
- **WHEN** the lead creates the candidate from the suggestion
- **THEN** cards.shot gets a new candidate version that names the cluster as its source, and the cluster shows "candidate created"

### Requirement: Cluster progress
The system SHALL show each cluster's stage (flagged, fix suggested, candidate created, evaluated, live) and, after its fix goes live, how many new flags joined it since.

#### Scenario: Fix went live
- **WHEN** the candidate made from a cluster is promoted
- **THEN** the cluster shows "live" with the date and the count of flags added after that date
