# music-and-voice Specification

## Purpose

Generates a film's score and voices inside the project through the same providers, with one designed
voice per character reused for every line, and records where each output belongs on the timeline.

## Requirements

### Requirement: Design a voice once
The system SHALL let a person design a voice for a character from a written description with the project's voice model, keep the chosen take as the voice's reference, and version the voice.

#### Scenario: Design Nell's voice
- **WHEN** a director generates three candidate takes from a description and keeps the second
- **THEN** Nell's voice version 1 uses that take as its reference

### Requirement: Lines cloned from the one reference
The system SHALL generate each line of a character from the voice's reference take with the line's text and acting direction, never redesigning the voice per line.

#### Scenario: Generate a line
- **WHEN** a line of Nell's is generated
- **THEN** the request uses Nell's voice reference and the output records the voice version

### Requirement: Lines from the script
The system SHALL propose voice lines from the approved breakdown's Said fields with character, scene and beat, and let a person edit text and direction before generating.

#### Scenario: Seed lines
- **WHEN** a maker seeds lines for a breakdown with twelve spoken beats
- **THEN** twelve lines are proposed, each with its speaker, scene and beat

### Requirement: Music cues from the cue sheet
The system SHALL propose music cues from the approved music card's cue sheet and generate a cue with the project's music model from its style prompt and length, with the cue's tempo taken from the beat grid when one is set.

#### Scenario: Generate a cue
- **WHEN** a maker generates cue 2 that spans scenes 3–4
- **THEN** a music clip is stored for cue 2 with its length matching the planned scenes

### Requirement: Placement hints for the timeline
The system SHALL store with every voice and music output where it belongs (scene, beat or shot, start offset, and cue or line) so the timeline can place it.

#### Scenario: Line placement
- **WHEN** a line for beat 12B is generated
- **THEN** the clip records beat 12B and an offset of 0 s

### Requirement: Audio quotes and lineage
The system SHALL quote voice and music runs like any generation and keep each audio output's lineage (text or style prompt, voice version, model, seed, settings).

#### Scenario: Local voice model
- **WHEN** a voice line runs on a local ComfyUI voice template
- **THEN** the quote shows zero cost and estimated GPU time and the clip's lineage names the template
