# frame-comments Specification

## Purpose

Lets reviewers pin notes and drawings to an exact frame of a take or to a keyframe, discuss them in threads, and turn them into tasks someone owns.

## Requirements

### Requirement: Comment on an exact frame
The system SHALL let a person with comment permission attach a comment to a specific frame number of a take version, or to a keyframe version, optionally at a point on the image.

#### Scenario: Frame-accurate comment
- **WHEN** a reviewer pauses take 2 on frame 57 and adds "hand clips the lamp"
- **THEN** the comment is stored on frame 57 and opening it seeks both the player and the timecode to frame 57

### Requirement: Draw on the frame
The system SHALL let a commenter draw strokes and arrows on the frame, stored with the comment in coordinates relative to the frame so they line up at any player size.

#### Scenario: Drawing shown at another size
- **WHEN** a comment with a circle drawn on a face is opened on a smaller screen
- **THEN** the circle is shown over the same face

### Requirement: Threads and resolution
The system SHALL let people reply to a comment and mark it resolved or reopen it, keeping all replies.

#### Scenario: Resolve
- **WHEN** an editor marks a comment resolved
- **THEN** it is hidden from the open list but still shown under "resolved" with its replies

### Requirement: Comments stay with their version
The system SHALL keep comments attached to the output version they were made on; a newer version starts without them and links to the earlier version's comments.

#### Scenario: New take version
- **WHEN** a new take is made after comments on the previous one
- **THEN** the new take shows no comments and a link to the previous take's comments

### Requirement: A comment becomes a task
The system SHALL let a person who can create tasks turn a comment into a task tied to the comment's shot, with an assignee and due date; the comment and task link to each other.

#### Scenario: Comment to task
- **WHEN** a producer turns the frame 57 comment into a task for the artist due Friday
- **THEN** the task appears in the artist's tasks linked to the shot, and the comment shows the task and its state
