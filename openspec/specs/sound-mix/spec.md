# sound-mix Specification

## Purpose

Makes music, voice and effects sit at the right level in every render: gain, fades, music ducking under voice, and a loudness target per platform that is measured, not assumed.

## Requirements

### Requirement: Gain and fades
The system SHALL apply track gain, clip gain and clip fade-in and fade-out lengths from the timeline when rendering.

#### Scenario: Fade out the music
- **WHEN** the music clip has a 2-second fade-out
- **THEN** the rendered music level falls to silence over the last 2 seconds of the clip

### Requirement: Ducking under voice
The system SHALL lower the music track by a set amount wherever a voice clip plays, with set attack and release times, when ducking is on for the timeline.

#### Scenario: Voice over music
- **WHEN** ducking is set to 9 dB and a voice line plays from 4 s to 7 s
- **THEN** the rendered music is about 9 dB lower between 4 s and 7 s than just before and after

### Requirement: Loudness target per render
The system SHALL normalise each render's integrated loudness and true peak to the target of its preset, and record the measured integrated loudness and true peak of the output.

#### Scenario: Streaming target
- **WHEN** a timeline is rendered with a preset targeting -14 LUFS and -1 dBTP
- **THEN** the output measures within 1 LU of -14 LUFS with true peak at or below -1 dBTP and the measurements are stored

#### Scenario: Silent timeline
- **WHEN** a timeline with no audio is rendered
- **THEN** the render succeeds with a silent track and the loudness is recorded as silent rather than failing
