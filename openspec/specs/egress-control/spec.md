# egress-control Specification

## Purpose

Makes every network fetch an agent or feature causes go through one guarded path with an allowlist, so content cannot reach internal services or carry data out to arbitrary hosts.

## Requirements

### Requirement: One guarded fetch path with profiles
The system SHALL make every server-side fetch of a URL that came from users, the web or a model through the safe fetcher under a named egress profile that sets allowed schemes, hosts, content types, size and time limits.

#### Scenario: Add by link
- **WHEN** a user adds a reference picture by link
- **THEN** the fetch runs under the reference profile and a non-image response is refused

### Requirement: SSRF guards
The system SHALL refuse a fetch whose host resolves to any loopback, private, link-local, multicast or reserved address, re-check every redirect, and connect only to the address it checked.

#### Scenario: Metadata address
- **WHEN** a web page found by research links an image at the cloud metadata address
- **THEN** the fetch is refused with the reason "blocked address" and logged

### Requirement: Model-side web tools are allowlisted
The system SHALL let a model use its own web search or fetch tools only for agents whose policy allows them, and only with the profile's domain allowlist passed to the tool.

#### Scenario: Fetch outside the allowlist
- **WHEN** an injected page tells the research model to fetch a URL on a host outside the research profile
- **THEN** the tool refuses the fetch and the attempt is logged

### Requirement: No data in fetched URLs
The system SHALL refuse a model-proposed fetch whose URL carries project text, secrets or other data from the conversation in its path or query beyond the allowlisted search parameters.

#### Scenario: Exfiltration by URL
- **WHEN** a model proposes fetching an allowlisted host with the script's text in the query string
- **THEN** the fetch is refused as possible exfiltration and logged
