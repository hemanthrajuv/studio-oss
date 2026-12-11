# judge-calibration Specification

## Purpose

Checks the AI judges that score outputs against blind human labels, so that a judge only decides promotions and draft-mode gates once people have shown it agrees with them.

## Requirements

### Requirement: Rubric and judge registry
The system SHALL list every judge the company can use, each the combination of a judge model, a judge prompt version and a rubric version, with what it applies to, where it is used and its calibration status and figures.

#### Scenario: Open the registry
- **WHEN** a lead opens the Judges tab
- **THEN** each judge shows its model, prompt version, rubric version, uses, calibration status, agreement and false-pass rate

### Requirement: Blind human labels
The system SHALL let a lead create a labelling task from a sample of outputs for a judge, and SHALL let labellers mark each criterion pass or fail and give an overall verdict without seeing the judge's scores or other labellers' labels.

#### Scenario: Label an output
- **WHEN** a reviewer opens the next item of a labelling task
- **THEN** they see the output and its inputs with the rubric's criteria, and no judge score or other label until they submit

### Requirement: Calibration figures
The system SHALL compute, per judge and per criterion, the agreement rate, Cohen's kappa, the false-pass rate (judge passes what people fail) and their confidence intervals from the labels, and SHALL mark the judge calibrated when it clears the company's bar on enough labels.

#### Scenario: Judge clears the bar
- **WHEN** 40 labelled outputs give kappa 0.71 and a false-pass rate of 6% against a bar of 0.6 and 10% on at least 30 labels
- **THEN** the judge is marked calibrated with those figures and the date

#### Scenario: Too few labels
- **WHEN** a judge has 12 labels
- **THEN** it shows its figures as provisional and is not calibrated

### Requirement: Uncalibrated judges need acknowledgement
The system SHALL show when an eval run's judge is not calibrated, and SHALL require the person promoting on that run to acknowledge it, recording the acknowledgement with the promotion.

#### Scenario: Promote on an uncalibrated judge
- **WHEN** a lead promotes a candidate whose winning run used an uncalibrated judge
- **THEN** Studio asks them to confirm they accept an uncalibrated judge, and records their confirmation

### Requirement: Shipped judges arrive calibrated
The system SHALL ship each library judge with the calibration figures and label count it was calibrated on, and SHALL treat a company's changed rubric version as a new judge that starts uncalibrated.

#### Scenario: Company edits the rubric
- **WHEN** a lead activates company rubric version 4.1 on top of library rubric v4
- **THEN** the judge for v4.1 starts uncalibrated while the library judge for v4 keeps its shipped figures
