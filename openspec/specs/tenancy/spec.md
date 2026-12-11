# tenancy Specification

## Purpose

Defines who owns data in Studio (company, organisation, project) and guarantees that one tenant can never see or change another tenant's data.

## Requirements

### Requirement: Ownership hierarchy
The system SHALL organise data as companies that contain organisations that contain projects. Every project belongs to exactly one organisation and one company.

#### Scenario: Create a project
- **WHEN** a member of an organisation creates a project with a title
- **THEN** the project belongs to that organisation and its company

### Requirement: Membership grants access
The system SHALL let a person see only the companies, organisations and projects they are a member of.

#### Scenario: Listing projects
- **WHEN** a person lists projects
- **THEN** only projects in organisations they belong to are returned

#### Scenario: Direct access to another tenant's project
- **WHEN** a person requests a project of a company they do not belong to by its id
- **THEN** the system answers 404, as if the project did not exist

### Requirement: Isolation enforced by the database
The system SHALL enforce tenant isolation in the database itself, so that a query that forgets to filter by tenant still returns no rows from another tenant.

#### Scenario: Unfiltered query
- **WHEN** application code runs a query on a tenant table without a tenant filter while acting for one company
- **THEN** only rows of that company are returned

#### Scenario: Cross-tenant write
- **WHEN** code acting for company A tries to insert or update a row belonging to company B
- **THEN** the database rejects the write

### Requirement: Active workspace
The system SHALL remember which organisation a person is working in and let them switch between organisations they belong to.

#### Scenario: Switch organisation
- **WHEN** a person who belongs to two organisations switches to the second
- **THEN** project lists and new projects use the second organisation
