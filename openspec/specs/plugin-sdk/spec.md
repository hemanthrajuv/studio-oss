# plugin-sdk Specification

## Purpose

Lets an outside author add a model vendor to Studio by writing estimate, generate and status in their own package, test it against a shared contract, and install it without changing Studio's code.

## Requirements

### Requirement: Published SDK package
The system SHALL publish a versioned Python package that exposes the generation provider interface, its request, quote, job-status and error types, and the plugin manifest type, with the same definitions the app uses.

#### Scenario: Interface matches the app
- **WHEN** the SDK version bundled with a Studio release is compared with that release's provider interface
- **THEN** the types and method signatures are identical

### Requirement: Plugin discovery by installation
The system SHALL discover provider plugins installed as Python packages that declare a Studio provider entry point, load them at start-up, and list each with its name, version, capabilities and licence.

#### Scenario: Install a plugin
- **WHEN** a self-hoster installs a provider package into the API and worker images and restarts
- **THEN** the provider appears in the model settings with its capabilities and licence

#### Scenario: Broken plugin
- **WHEN** a plugin fails to load or declares an SDK major version the app does not support
- **THEN** Studio starts without it and the admin page shows the plugin and the reason it was skipped

### Requirement: Plugin manifest
The system SHALL require each plugin to declare its name, version, supported SDK version, capabilities (image, video, audio, edit, upscale), the settings and secrets it needs, its own licence, and the licences of models it can call.

#### Scenario: Missing licence
- **WHEN** a plugin's manifest has no licence
- **THEN** the plugin is not loaded and the reason is shown

### Requirement: Conformance test kit
The system SHALL provide a test kit that runs a plugin against the provider contract (quotes before work, job ids, status transitions, real error messages, cancellation, no network when given recorded fixtures) and reports each failed rule.

#### Scenario: Template passes
- **WHEN** the conformance kit runs against the template plugin
- **THEN** every contract test passes without network access

#### Scenario: Plugin skips quotes
- **WHEN** a plugin's generate starts paid work without a prior estimate for the same request
- **THEN** the kit fails the "quote before paid work" rule

### Requirement: Plugin template and guide
The system SHALL provide a plugin template project and a guide that take an author from a copy of the template to an installed, tested plugin.

#### Scenario: From template to installed
- **WHEN** an author copies the template, renames it and runs its tests
- **THEN** the tests pass and the guide's install steps make it appear in Studio
