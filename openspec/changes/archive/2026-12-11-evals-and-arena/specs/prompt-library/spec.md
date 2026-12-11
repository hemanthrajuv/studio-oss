# Spec Delta

## MODIFIED Requirements

### Requirement: Promotion needs a winning eval and a person
The system SHALL make a candidate live only when a person with promote permission asks and the candidate has won an eval run against the current live version on the current rubric version, or has a significant arena win over the current live version; the previous live version becomes retired and is kept.

#### Scenario: Promote without a win
- **WHEN** a lead tries to promote a candidate that has no winning eval run and no significant arena win
- **THEN** the promotion is refused, naming the missing evidence

#### Scenario: Promote after a win
- **WHEN** a lead promotes a candidate that won its eval run
- **THEN** it becomes live, the old live version is retired, and the change is recorded with who and when

#### Scenario: Promote on an arena win
- **WHEN** a lead promotes a candidate whose arena pool shows a significant win over the live version
- **THEN** it becomes live and the promotion records the pool and its rating snapshot as the evidence
