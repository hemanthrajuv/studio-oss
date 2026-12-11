# content-packs Specification

## Purpose

Lets anyone add presets, rubrics, prompt templates, scenarios and benchmark priors to Studio as plain, sourced, tested files, and gives every install useful starter packs and a searchable craft index built from them.

## Requirements

### Requirement: Pack file format
The system SHALL read a content pack as a folder with a manifest (name, version, licence, description) and entries as YAML or Markdown files, each with an id, kind (preset, rubric, prompt, scenario, benchmark, note), title, body fields for its kind, and at least one source.

#### Scenario: Valid pack
- **WHEN** a folder with a manifest and well-formed entries is placed in the packs directory
- **THEN** its entries are installed and listed under the pack

#### Scenario: Entry without a source
- **WHEN** an entry has no source
- **THEN** the pack fails validation and none of its entries are installed

### Requirement: Pack tests
The system SHALL validate every pack against the format and run the pack's own tests (for example, a prompt template renders with its sample variables, rubric weights sum to one) with one command, using no real model.

#### Scenario: Broken pack in CI
- **WHEN** a contributor changes a rubric so its weights sum to 0.9
- **THEN** the pack test command fails naming the rubric and the rule

### Requirement: Loading and failure reporting
The system SHALL load installed packs at start and when their files change; a pack that fails validation is skipped and reported in the health check and in the packs list, while other packs still load.

#### Scenario: One bad pack
- **WHEN** one of four packs is invalid at start
- **THEN** the other three load and the health check names the failing pack and its error

### Requirement: Craft index
The system SHALL keep a searchable index of every installed entry, rebuilt only from the installed pack files and never edited by hand, and SHALL show each entry on its own page with its pack, licence and sources.

#### Scenario: Search
- **WHEN** a member searches the craft index for "gaze"
- **THEN** matching entries are listed and each opens a page showing its text and sources

#### Scenario: Pack removed
- **WHEN** a pack's folder is removed and the app reloads packs
- **THEN** its entries disappear from the index

### Requirement: Pack prompts and rubrics enter through the library
The system SHALL bring pack prompts and rubrics to companies only through the shipped library: a maintainer command imports a changed pack prompt or rubric as a new library version, and the repository check SHALL fail when a repository pack's prompt or rubric matches no library version of its key.

#### Scenario: Pack edited without import
- **WHEN** a contributor changes a prompt in a repository pack and does not run the import
- **THEN** the check fails naming the pack entry and the library key

#### Scenario: Updated pack prompt
- **WHEN** an imported pack prompt reaches a company that already has that prompt live
- **THEN** the company gets it as a candidate and its live version is unchanged

### Requirement: Starter packs
The system SHALL ship starter packs for camera presets, lighting presets, a composition rubric, model prompt templates, and scenarios with benchmark priors, written fresh under CC-BY-4.0, every entry citing a public source and containing no copied course text.

#### Scenario: Fresh install
- **WHEN** a new workspace opens the preset chips, rubrics and model picks
- **THEN** they are filled from the starter packs and each entry shows its source
