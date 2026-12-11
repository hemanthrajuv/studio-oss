# keyframes Specification

## Purpose

Generates the start frames of shots, cheap drafts first and paid finals only from a chosen draft, and
records exactly what made each frame so any frame can be explained, repeated or improved.

## Requirements

### Requirement: Generate draft keyframes for a shot
The system SHALL generate one or more draft keyframes for a shot with the project's keyframe draft model, from the shot's keyframe prompt, chosen chips, shot references and the held locks of its characters.

#### Scenario: Four drafts
- **WHEN** a director generates four drafts for shot 12B with a local draft model
- **THEN** four draft keyframes appear for 12B, each with its own seed, as versions of the shot's keyframes

### Requirement: Gate D before keyframes
The system SHALL refuse keyframe generation while the project's Gate D has not been passed, naming what is still missing for it.

#### Scenario: Missing reference
- **WHEN** keyframes are requested before Gate D is passed and the prop "Tag board" has no kept picture
- **THEN** the request is refused as gate closed, naming "Tag board", with a link to the references page

### Requirement: Finals only from a chosen draft
The system SHALL render a final keyframe only from a chosen draft, reusing that draft's prompt, chips, references, locks and seed where the final model accepts a seed, with the keyframe final model.

#### Scenario: Final without a draft
- **WHEN** a final is requested for a shot with no chosen draft
- **THEN** the request is refused with "choose a draft first"

#### Scenario: Final from draft
- **WHEN** a director chooses draft 3 of 12B and renders the final
- **THEN** the final records draft 3 as its source and uses the same prompt and references

### Requirement: Full lineage on every keyframe
The system SHALL store with each keyframe the prompt as typed, the prompt as sent, every prompt part with its source (shot plan, chip and pack version, lock version, house rule), the reference images with roles and checksums, model, provider, seed, settings, quote, run, licence acknowledgement and prompt version slot.

#### Scenario: Open lineage
- **WHEN** a person opens a keyframe's lineage
- **THEN** every listed input is shown and each prompt part names where it came from

### Requirement: Locked descriptors are pasted word for word
The system SHALL include the held lock descriptor of every character in the shot exactly as written, and SHALL write "outfit exactly as in the reference picture" in place of an outfit description when a wardrobe reference is attached.

#### Scenario: Descriptor in prompt
- **WHEN** a keyframe is generated for a shot with Nell, whose lock is held
- **THEN** the prompt as sent contains Nell's descriptor character for character and the lineage names the lock version

### Requirement: Versions linked both ways
The system SHALL keep every keyframe, link each to the keyframe it was derived from (re-roll, final, edit) and list the keyframes derived from it, and mark keyframes needs a look when a lock, reference or chip pack version they used is superseded.

#### Scenario: Earlier and later
- **WHEN** a person opens a final keyframe made from a draft
- **THEN** the draft is shown as earlier and any later re-roll or edit as later

#### Scenario: Lock superseded
- **WHEN** Nell's lock version 3 is held while 12B's keyframes used version 2
- **THEN** those keyframes show needs a look naming the lock change, and are not changed

### Requirement: Choose the shot's keyframe
The system SHALL let a person with edit rights choose one keyframe as the shot's current keyframe, shown in the storyboard slot.

#### Scenario: Choose
- **WHEN** a director chooses final keyframe 5 for 12B
- **THEN** the storyboard card for 12B shows it

### Requirement: Prompt lint
The system SHALL warn, before quoting, about prompt text known to fail: negations, camera or lens brand names, and a person looking at the camera.

#### Scenario: Negation
- **WHEN** a prompt contains "hard hat off"
- **THEN** a warning suggests describing what should be seen instead

### Requirement: Generate lock test images
The system SHALL generate a character lock's test images from its descriptor, plate and each test's purpose, marked generated, through the same quote rules.

#### Scenario: Generate test set
- **WHEN** a director generates the test set for Nell's lock version 2
- **THEN** five images are generated, each attached to its test and waiting for a verdict
