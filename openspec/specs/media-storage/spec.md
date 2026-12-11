# media-storage Specification

## Purpose

Stores media (images, video, audio, documents) for projects and serves it only to people allowed to see it, on local disk or any S3-compatible store.

## Requirements

### Requirement: Storage chosen by configuration
The system SHALL store media on local disk or on any S3-compatible store, selected by configuration alone, with no code change.

#### Scenario: Switch to S3-compatible store
- **WHEN** an operator sets the object backend to s3 with a bucket and endpoint
- **THEN** new uploads are written there and served from there

### Requirement: Upload media to a project
The system SHALL let a project member upload a file to a project, record its type, size and checksum, and refuse files over the configured size limit or of types not on the allowed list.

#### Scenario: Upload an image
- **WHEN** a member uploads a PNG to a project
- **THEN** the file is stored and listed as a project asset with its type and size

#### Scenario: Disallowed file
- **WHEN** a member uploads an executable or a file over the size limit
- **THEN** the upload is refused and nothing is stored

#### Scenario: Type is sniffed, not trusted
- **WHEN** a file named photo.png contains HTML
- **THEN** the upload is refused

### Requirement: Signed, expiring media URLs
The system SHALL serve media only through URLs that are signed for one object and expire within 1 hour.

#### Scenario: Valid link
- **WHEN** a project member opens a media URL issued to them within its lifetime
- **THEN** the media is served

#### Scenario: Expired or altered link
- **WHEN** a media URL is used after it expires or with any part changed
- **THEN** the request is refused with 403

#### Scenario: Not a member
- **WHEN** a person asks for a media URL for an asset in a project they cannot see
- **THEN** the system answers 404
