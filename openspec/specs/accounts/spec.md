# accounts Specification

## Purpose

Lets a person create an account, sign in safely, stay signed in, and sign out, and gives every new account a ready workspace.

## Requirements

### Requirement: Sign up with email and password
The system SHALL let a person create an account with an email address, a display name and a password of at least 10 characters. Emails are unique, compared case-insensitively.

#### Scenario: New account
- **WHEN** a person submits a new email, a name and a valid password
- **THEN** an account is created, the person is signed in, and they land on their workspace

#### Scenario: Email already used
- **WHEN** a person signs up with an email that already has an account, in any letter case
- **THEN** the sign-up is refused with a message that does not reveal account details

#### Scenario: Weak password
- **WHEN** the password is shorter than 10 characters
- **THEN** the sign-up is refused and no account is created

### Requirement: Personal workspace on sign-up
The system SHALL create, for every new account, a company and one organisation owned by that person, with no setup screens shown.

#### Scenario: Solo start
- **WHEN** a new account is created
- **THEN** the person owns a workspace of one and can create a project immediately

### Requirement: Sign in
The system SHALL sign a person in when the email and password match, and refuse otherwise with the same message for unknown email and wrong password.

#### Scenario: Correct credentials
- **WHEN** a person signs in with a matching email and password
- **THEN** a session is started and they are signed in

#### Scenario: Wrong credentials
- **WHEN** the email is unknown or the password is wrong
- **THEN** sign-in fails with one generic message

#### Scenario: Repeated failures
- **WHEN** more than 10 failed attempts are made for one email within 15 minutes
- **THEN** further attempts for that email are refused until the window passes

### Requirement: Sessions
The system SHALL keep a signed-in person signed in through a session that expires after 30 days of inactivity, and SHALL never expose the session token to page scripts.

#### Scenario: Session carried by cookie
- **WHEN** a person is signed in
- **THEN** each request is authenticated by an HttpOnly, SameSite cookie

#### Scenario: Expired session
- **WHEN** a session has been idle for more than 30 days
- **THEN** the next request is treated as signed out

### Requirement: Request forgery protection
The system SHALL reject any state-changing request that does not carry a valid CSRF token or that comes from a foreign origin.

#### Scenario: Missing CSRF token
- **WHEN** a signed-in browser sends a POST, PUT, PATCH or DELETE without the CSRF token
- **THEN** the request is refused with 403 and nothing changes

#### Scenario: Foreign origin
- **WHEN** a state-changing request carries an Origin header that is not the app's own
- **THEN** the request is refused with 403

### Requirement: Sign out
The system SHALL let a person sign out of the current session or of every session at once.

#### Scenario: Sign out here
- **WHEN** a person signs out
- **THEN** the current session stops working and other sessions continue

#### Scenario: Sign out everywhere
- **WHEN** a person chooses sign out everywhere
- **THEN** every session of that account stops working
