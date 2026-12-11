# upscale Specification

## Purpose

Lets an editor raise the resolution of chosen shots on their own GPU or through a provider, after grading, while always keeping the original take.

## Requirements

### Requirement: Grade a clip
The system SHALL let an editor set a per-clip grade (a LUT from the project or basic exposure, contrast, saturation and temperature) that is applied in renders and stored with the clip.

#### Scenario: Grade applied in render
- **WHEN** a clip has a LUT set and the timeline is rendered
- **THEN** the rendered frames of that clip have the LUT applied and other clips do not

### Requirement: Upscale chosen shots with a quote
The system SHALL upscale the selected clips' source ranges through an upscale-capable generation provider, showing a quote (money or GPU time) first and starting only after an explicit yes.

#### Scenario: Local GPU upscale
- **WHEN** an editor selects 10A and 12C for 2x upscale on local ComfyUI
- **THEN** the quote shows estimated GPU time and no cost, and two upscale jobs start only after they confirm

#### Scenario: No yes
- **WHEN** the editor closes the quote without confirming
- **THEN** no upscale job starts

### Requirement: Grade first, original kept
The system SHALL bake the clip's grade into the input before upscaling, store the upscaled result as a new version of the take with lineage to the original, provider, model and settings, and keep the original take unchanged.

#### Scenario: Upscaled version
- **WHEN** the upscale of 12C finishes
- **THEN** a new take version exists with lineage to the original, the timeline clip offers original or upscaled, and choosing upscaled saves a new timeline version

#### Scenario: Upscale fails
- **WHEN** the provider fails
- **THEN** the job shows the provider's real error, the timeline is unchanged and the original is still used
