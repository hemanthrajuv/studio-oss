# asset-library Specification

## Purpose

Keeps characters, locations and props as reusable assets, company-wide or per project, each state as
its own asset, so a face or a place made once can be found by tags and used again in later films.

## Requirements

### Requirement: Assets scoped to company or project
The system SHALL store each character, location and prop asset either company-wide or in one project, and SHALL let a project use a company-wide asset without copying it.

#### Scenario: Reuse a company character
- **WHEN** a maker adds the company-wide asset "Nell" to a new project
- **THEN** the project lists "Nell" with her card, pictures and lock, and edits to her card are seen in every project that uses her

#### Scenario: Project asset stays in its project
- **WHEN** a person in another project of the same company browses the library
- **THEN** project-scoped assets of other projects are not listed

### Requirement: Each state is its own asset
The system SHALL let a person add a state (such as wet or night) to an asset as a separate asset linked to its base, with its own card, pictures and lock.

#### Scenario: Add a wet state
- **WHEN** a director adds the state "wet" to the location "Pit head"
- **THEN** "Pit head (wet)" exists as its own asset linked to "Pit head", with no pictures until some are kept for it

### Requirement: Found by tags
The system SHALL let assets carry free tags and be filtered by kind, tag, scope and name.

#### Scenario: Filter by tag
- **WHEN** a person filters the library by tag "mine" and kind location
- **THEN** only locations tagged "mine" that the person can see are listed

### Requirement: Breakdown elements map to assets
The system SHALL link each character, location and prop element of a project's breakdown to one asset, creating a project asset for an unmatched element when cards are set up, and SHALL let a person relink an element to another asset.

#### Scenario: Relink to an existing asset
- **WHEN** a producer links the breakdown character "MOM" to the existing company asset "Nell"
- **THEN** the project's card for that character is Nell's card and no duplicate asset is created

### Requirement: Promote a project asset
The system SHALL let a person with library rights make a project asset company-wide, keeping its versions, pictures and lock.

#### Scenario: Promote
- **WHEN** an owner promotes the project asset "Safety lamp" to company-wide
- **THEN** it appears in the company library with its history intact and the project still uses it
