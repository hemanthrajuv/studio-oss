# repo-hygiene Specification

## Purpose

Keeps the public repository legally clean, free of private material, open to contributors, and checked for security problems before and after it opens.

## Requirements

### Requirement: Licence and headers
The repository SHALL carry AGPL-3.0-or-later as its core licence and CC-BY-4.0 for content packs, and every source file SHALL carry an SPDX licence header; continuous integration SHALL fail on a file without a valid header.

#### Scenario: New file without a header
- **WHEN** a pull request adds a Python or TypeScript file with no SPDX header
- **THEN** the header check fails naming the file

#### Scenario: Pack file
- **WHEN** a file under packs/ is checked
- **THEN** it must carry the CC-BY-4.0 identifier, not the core licence

### Requirement: Developer sign-off
Continuous integration SHALL fail a pull request that has any commit without a Developer Certificate of Origin sign-off line matching the commit author.

#### Scenario: Unsigned commit
- **WHEN** a pull request contains a commit without "Signed-off-by"
- **THEN** the DCO check fails and names the commit

### Requirement: No private material in the public history
The public repository SHALL contain no private material in any commit: no personal agent commands or skills, no course notes, no private network addresses or hostnames, no secrets, and no media without a stated licence; a scan SHALL run before the first publish and on every pull request.

#### Scenario: Pre-publish scan
- **WHEN** the public history is prepared
- **THEN** a secret and private-pattern scan over every commit reports zero findings and the report is kept

#### Scenario: Private address in a pull request
- **WHEN** a pull request adds a Tailscale address or a personal hostname
- **THEN** the scan fails naming the file and line

#### Scenario: Sample media
- **WHEN** the repository ships sample media
- **THEN** each file is listed with its licence and source in the notices

### Requirement: Third-party notices and licence check
The repository SHALL ship a notices file listing every bundled or shipped third-party component with its licence, and continuous integration SHALL fail when a dependency's licence is not on the allowed list or the notices file is out of date.

#### Scenario: Disallowed dependency
- **WHEN** a pull request adds a dependency under a licence not on the allowed list
- **THEN** the licence check fails naming the package and licence

#### Scenario: Bundled tools
- **WHEN** the notices file is generated
- **THEN** it includes ffmpeg's build licence, OpenTimelineIO and every installed plugin's declared licence

### Requirement: Contributor guide and pack template
The repository SHALL include a contributor guide explaining where a change belongs (core, provider plugin, tool plugin, content pack), how to run tests and sign off, and a content pack template whose own test passes.

#### Scenario: Pack template test
- **WHEN** the test suite runs
- **THEN** the pack template validates with the content-pack checker and its example test passes

### Requirement: Security pass
The project SHALL test every API route against every role so a route without a declared permission fails the suite, scan dependencies for known vulnerabilities in continuous integration, and publish a security policy with a private reporting address.

#### Scenario: New route without a permission
- **WHEN** a developer adds an API route that is not in the permission map
- **THEN** the authorisation matrix test fails naming the route

#### Scenario: Role limit holds
- **WHEN** the matrix test calls each route as each role
- **THEN** every call a role is not allowed answers 403 or 404 and every allowed call does not

#### Scenario: Known vulnerability
- **WHEN** a dependency has a published high-severity vulnerability
- **THEN** the dependency audit fails
