# review-gates Specification

## Purpose

Makes downstream work wait for a named person's sign-off on the exact item it builds on, so that nothing is animated or spent on before the right person has approved it, and explains every block.

## Requirements

### Requirement: Keyframe sign-off before animation
The system SHALL refuse to start a video take from a keyframe version until the keyframe gate's named approver has approved that exact version, when the gate is enabled for the project.

#### Scenario: Unsigned keyframe
- **WHEN** an artist asks to animate a keyframe version the director has not approved
- **THEN** no take is created, nothing is quoted or spent, and the action is refused

#### Scenario: Signed keyframe
- **WHEN** the named approver has approved the keyframe version
- **THEN** animation can be requested as usual

#### Scenario: Approved by someone else
- **WHEN** a producer, who is not the named approver, approves the keyframe version
- **THEN** the gate stays closed until the named approver approves it

### Requirement: Named approver per gate
The system SHALL give each review gate one named approver (a person or a role), defaulting to the approver of the project's generation stage, and SHALL let a person with gate-management permission change the approver or turn the gate off for the project. Changes are recorded in the activity log.

#### Scenario: Default approver
- **WHEN** a project whose generation stage approver is the director is created
- **THEN** the keyframe gate names the director

#### Scenario: Change approver
- **WHEN** a producer sets the keyframe gate's approver to a second director
- **THEN** only the second director's approval opens the gate from then on, and the change appears in the activity log

### Requirement: Blocked actions explain why
The system SHALL answer a blocked action with the gate's name, the item and version it waits on, and the approver it waits for, in the API response and in the interface where the action was attempted.

#### Scenario: Explanation in the interface
- **WHEN** an artist presses Animate on an unsigned keyframe
- **THEN** the button explains that keyframe 12B v3 is waiting for sign-off by the director

#### Scenario: Explanation through the API
- **WHEN** the same action is attempted through the API, the copilot or an MCP tool
- **THEN** the response is a conflict carrying the gate, item, version and approver

### Requirement: Gates hold on every path
The system SHALL check review gates on the server where the gated action is performed, so no caller can skip them.

#### Scenario: Direct API call
- **WHEN** a person posts directly to the animate endpoint for an unsigned keyframe
- **THEN** the request is refused exactly as in the interface

### Requirement: Solo workspace
The system SHALL treat the owner of a workspace of one as the approver of every gate and SHALL not show gate approver settings there.

#### Scenario: Solo maker animates
- **WHEN** a solo maker approves their own keyframe and presses Animate
- **THEN** animation proceeds and no approver settings were ever shown
