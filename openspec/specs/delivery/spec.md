# delivery Specification

## Purpose

Turns a locked cut into the files each platform needs, checks it against a delivery checklist, and exports it for other editors and for client review.

## Requirements

### Requirement: Platform presets
The system SHALL offer delivery presets, each fixing resolution, aspect handling, frame rate, video and audio codec, bitrate, loudness target and true peak, and SHALL let a company add or change its own presets without changing the built-in ones.

#### Scenario: Built-in presets
- **WHEN** a producer opens Delivery
- **THEN** at least YouTube 16:9, vertical 9:16, square 1:1, a broadcast master and a review proxy are offered with their settings shown

#### Scenario: Company preset
- **WHEN** an owner saves a "Client X 4:5" preset
- **THEN** it is offered on every project of that company and not to other companies

### Requirement: Deliver a timeline version
The system SHALL render one chosen timeline version to every selected preset, reframing to the preset's aspect by crop at a chosen horizontal position or by padding, and list each output with its settings, measured loudness and download link.

#### Scenario: Three versions from one cut
- **WHEN** a producer delivers version 12 to YouTube, vertical and square
- **THEN** three files are produced from version 12, each with the preset's size and loudness, and all three name version 12

#### Scenario: Timeline changed after delivery
- **WHEN** the timeline gets version 13 after a delivery of version 12
- **THEN** the delivery stays tied to version 12 and shows that a newer cut exists

### Requirement: Delivery checklist
The system SHALL show a checklist per delivery with automatic items (loudness within target, duration within platform limit, no clip needs a look, no output made with a model whose licence forbids this use) and manual items, and SHALL require an explicit "deliver anyway" with a reason when any item is open.

#### Scenario: Research-only model in a client cut
- **WHEN** a clip's take was made by a model licensed for research only and the project is client work
- **THEN** the licence item fails, naming the clip and model

#### Scenario: Deliver anyway
- **WHEN** a producer marks a delivery done with one open item and gives a reason
- **THEN** the delivery is marked done and the open item and reason are recorded

#### Scenario: Solo checklist
- **WHEN** a solo maker opens the checklist
- **THEN** no client-approval item is shown

### Requirement: Captions
The system SHALL produce SRT and WebVTT caption files from the voice clips' line text and timeline positions, editable before export.

#### Scenario: Caption file
- **WHEN** a producer exports captions for version 12
- **THEN** each voice line appears once with start and end times matching its clip to the frame

### Requirement: OTIO export
The system SHALL export a timeline version as an OpenTimelineIO file whose clips, tracks and timings match the timeline, optionally bundled with its source media.

#### Scenario: Open in another editor
- **WHEN** an editor exports version 12 as OTIO with media
- **THEN** the archive holds an .otio file and the media it references by relative path, and reading the file back gives the same clips, order and frame ranges

### Requirement: Hand a cut to client review
The system SHALL let a team project send a delivered output to client review as a deliverable, so rounds and comments are counted by the client-review capability.

#### Scenario: Send for review
- **WHEN** a producer sends the YouTube output of version 12 for client review
- **THEN** a client-review deliverable is created for that file and the delivery shows its round count

### Requirement: Delivery access by permission
The system SHALL let only people with the delivery permission create deliveries, change presets or tick checklist items; any project member may download outputs.

#### Scenario: Artist tries to deliver
- **WHEN** an artist starts a delivery through the API
- **THEN** the system answers 403
