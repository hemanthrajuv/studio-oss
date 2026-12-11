# Spec Delta

## ADDED Requirements

### Requirement: Hosted vendor with your own key
The system SHALL offer one hosted generation vendor behind the same provider contract, used with the company's own vendor key, so the vendor bills the company directly and Studio never pays for or resells the run.

#### Scenario: Connect the vendor
- **WHEN** an owner saves a vendor key and tests it
- **THEN** the vendor's models appear as available in the catalogue and runs bill the owner's vendor account

#### Scenario: No key
- **WHEN** no vendor key is saved
- **THEN** the vendor's models are listed as not available with "add your key"

### Requirement: Live vendor price in quotes
The system SHALL quote hosted-vendor runs from the vendor's current published price fetched at quote time (reused for at most one hour), show when the price was fetched, and refuse to quote when no current price can be obtained.

#### Scenario: Price shown with its time
- **WHEN** a director quotes two takes on a hosted video model
- **THEN** the quote shows the vendor's unit price and the time it was fetched

#### Scenario: Price unavailable
- **WHEN** the vendor's price cannot be fetched and no price from the last hour is held
- **THEN** no quote is given and the reason is shown, so no paid run can start
