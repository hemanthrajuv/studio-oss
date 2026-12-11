# project-templates Specification

## Purpose

Gives each kind of film the right series of stages from the start, lets a house save its own template, and
lets a project rename, remove or reorder its own stages without affecting any other project.

## Requirements

### Requirement: Four built-in templates
The system SHALL offer four built-in project templates: short film, ad, music video and episode. Each template SHALL list its stages in order, and each stage SHALL have a kind, a display name, an approver and a checklist.

#### Scenario: Short film stages
- **WHEN** a person looks at the short film template
- **THEN** it lists Premise, Script, Breakdown, Pre-production, References, Generation, Review, Edit and Delivery, in that order

#### Scenario: Music video differs
- **WHEN** a person looks at the music video template
- **THEN** it has a Treatment stage of the premise kind, a Music stage, and no Script stage

### Requirement: Start a project from a template
The system SHALL create a new project's stages as a copy of the chosen template's stages, so later edits to the template do not change existing projects. With no template chosen, the short film template SHALL be used.

#### Scenario: New ad
- **WHEN** a producer creates a project from the ad template
- **THEN** the project has the ad template's stages, approvers and checklists

#### Scenario: Template edited later
- **WHEN** a house template is changed after a project was created from it
- **THEN** that project's stages are unchanged

### Requirement: House templates
The system SHALL let a person with the permission to manage templates save a project's current stages as a named house template for the workspace, and edit or delete house templates. Built-in templates SHALL not be editable.

#### Scenario: Save as house template
- **WHEN** a producer saves project P's stages as "Brand ad"
- **THEN** "Brand ad" is offered alongside the built-in templates when anyone in the workspace starts a project

#### Scenario: Built-in protected
- **WHEN** someone tries to edit the built-in short film template
- **THEN** the request is refused with 403

### Requirement: Edit a project's stages
The system SHALL let a person with the permission to edit stages rename, reorder and remove a project's stages, and add a stage of any known kind. A stage's kind SHALL not change when it is renamed.

#### Scenario: Rename
- **WHEN** a director renames the Premise stage to "Concept"
- **THEN** the stage shows as Concept everywhere in that project and still behaves as the premise stage

#### Scenario: Remove an empty stage
- **WHEN** a producer removes the References stage from a project with no tasks or work in it
- **THEN** the stage disappears and the stage after it follows the stage before it

#### Scenario: Remove a stage that holds work
- **WHEN** a producer removes a stage that has tasks or work items
- **THEN** the request is refused with a message naming what is in the stage, unless they choose a stage to move the tasks to

### Requirement: Solo start stays one click
The system SHALL let a solo maker create a project with only a title, using the default template, with no stage or approver questions.

#### Scenario: Solo new project
- **WHEN** a solo maker types a title and presses Create
- **THEN** the project opens on its desk with the short film stages and the maker as every stage's approver
