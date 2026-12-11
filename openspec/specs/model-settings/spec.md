# model-settings Specification

## Purpose

Lets a company and a project choose which model does each generation step, from a catalogue that shows
each model's licence, cost and notes, so every run uses a deliberate choice.

## Requirements

### Requirement: Model catalogue
The system SHALL list every model offered by installed providers with its kind, operations, provider, availability, licence summary, price or GPU-time basis, maximum reference images and notes.

#### Scenario: Unconfigured provider
- **WHEN** a provider's credentials are missing
- **THEN** its models are listed as not available with the reason

### Requirement: A model per step
The system SHALL let a company set a default model for each step (keyframe draft, keyframe final, image edit, video draft, video final, music, voice) and let a project override any step.

#### Scenario: Project overrides company
- **WHEN** the company's keyframe final model is A and a project sets B
- **THEN** keyframe finals in that project use B and other projects use A

#### Scenario: Nothing chosen
- **WHEN** a step has no model at company or project level
- **THEN** generation for that step is refused with "choose a model for this step"

### Requirement: Model by complexity band
The system SHALL let a company or project choose a video model per shot complexity band and SHALL show each shot's suggested model from its band, falling back to the step's model.

#### Scenario: Hard shot suggestion
- **WHEN** the project maps band hard to model C and a shot is banded hard
- **THEN** the shot list shows C as the suggested video model

### Requirement: Only usable models can be chosen
The system SHALL refuse a setting that names a model not in the catalogue, not available, or not offering the step's operation.

#### Scenario: Wrong kind
- **WHEN** a person sets an audio model as the keyframe model
- **THEN** the setting is refused with the reason
