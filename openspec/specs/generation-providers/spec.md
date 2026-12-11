# generation-providers Specification

## Purpose

Lets any image, video or audio model vendor plug into Studio through one small contract, keeps the
user's keys private, and records every generation run with what it cost and how long it took.

## Requirements

### Requirement: Provider contract
The system SHALL accept a generation provider that declares its models and operations and implements estimate (price or GPU time for a request), generate (start work, return a handle) and status (state, progress, outputs, error, measured cost and time), with cancel optional.

#### Scenario: Install a plugin
- **WHEN** an operator installs a package that registers a provider
- **THEN** its models appear in the model catalogue after restart, marked available once the provider is configured

#### Scenario: Broken plugin
- **WHEN** a registered provider fails to load
- **THEN** the app still starts, the provider is listed as unavailable with its load error, and its models cannot be chosen

### Requirement: Credentials stay with the user
The system SHALL store provider credentials per company encrypted at rest, never return them through any API, never write them to logs, traces or job records, and let an owner test, replace or remove them.

#### Scenario: Read back a key
- **WHEN** an owner opens provider settings after saving a key
- **THEN** only the last four characters and when it was saved are shown

#### Scenario: Test connection
- **WHEN** an owner tests a configured provider
- **THEN** the result says connected or shows the provider's real error

### Requirement: Mock provider
The system SHALL ship a mock provider that returns deterministic images, short video and audio for any request without a network or GPU, with a non-zero test price option, used by tests and demos.

#### Scenario: Same request, same output
- **WHEN** the mock provider is asked twice with the same prompt and seed
- **THEN** both outputs are byte-identical

### Requirement: Local ComfyUI provider
The system SHALL run image, video and audio models on a configured ComfyUI server from stored workflow templates that map prompt, seed, size, length and reference images into the graph, and SHALL report progress, wall time and peak GPU memory.

#### Scenario: Run a template
- **WHEN** a keyframe is generated with a ComfyUI image template
- **THEN** progress messages stream to the job, the output image is stored, and the run records wall time and peak GPU memory

#### Scenario: ComfyUI unreachable
- **WHEN** the ComfyUI server cannot be reached
- **THEN** the run fails with the connection error and no charge is recorded

### Requirement: Every run is recorded
The system SHALL record each generation run with company, project, person, provider, model, operation, request, quote, outputs, state, real error, measured cost, GPU seconds, wall time and peak memory.

#### Scenario: Failed run
- **WHEN** a provider reports a failure
- **THEN** the run is kept with the provider's error text and the time spent

### Requirement: Runs in the generation pool
The system SHALL execute generation in the generation worker pool, polling the provider until done, storing outputs as project media, and forwarding cancellation to providers that support it.

#### Scenario: Cancel a running generation
- **WHEN** a person cancels a running generation on a provider that supports cancel
- **THEN** the provider is told to stop and the run ends cancelled

### Requirement: Hosted vendor with your own key
The system SHALL offer one hosted generation vendor behind the same provider contract, used with the company's own vendor key, so the vendor bills the company directly and Studio never pays for or resells the run.

#### Scenario: Connect the vendor
- **WHEN** an owner saves a vendor key and tests it
- **THEN** the vendor's models appear as available in the catalogue and runs bill the owner's vendor account

#### Scenario: No key
- **WHEN** no vendor key is saved
- **THEN** the vendor's models are listed as not available with "add your key"

### Requirement: Live vendor price in quotes
The system SHALL quote hosted-vendor runs from the vendor's current published price fetched at quote time (reused for at most one hour), show when the price was fetched, and refuse to quote when no current price can be obtained.

#### Scenario: Price shown with its time
- **WHEN** a director quotes two takes on a hosted video model
- **THEN** the quote shows the vendor's unit price and the time it was fetched

#### Scenario: Price unavailable
- **WHEN** the vendor's price cannot be fetched and no price from the last hour is held
- **THEN** no quote is given and the reason is shown, so no paid run can start
