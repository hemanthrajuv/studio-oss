# cost-quotes Specification

## Purpose

Shows the price of every generation run before it starts, from the provider's own estimate, and makes
sure nothing paid runs without an explicit yes or past a project's cap.

## Requirements

### Requirement: Quote before every run
The system SHALL produce a quote for every generation request from the provider's estimate, listing each item (model, operation, count, unit price, amount), the total, estimated GPU time for local runs, licence warnings and an expiry time.

#### Scenario: Quote a paid run
- **WHEN** a director asks for four final keyframes on a paid model
- **THEN** a quote lists four items with unit price and total, expiring in 15 minutes, and nothing is generated yet

#### Scenario: Local run
- **WHEN** a request uses only local models
- **THEN** the quote shows zero cost and estimated GPU time, and the run starts without asking for a yes

### Requirement: Explicit yes for paid runs
The system SHALL start a paid run only after a person with spending rights accepts its unexpired quote, and SHALL record who accepted it and when.

#### Scenario: Run without acceptance
- **WHEN** a paid generation is requested without an accepted quote
- **THEN** it is refused with "quote required" and the quote to accept

#### Scenario: No spending rights
- **WHEN** an artist without spending rights tries to accept a paid quote
- **THEN** acceptance is refused with 403 and the quote can be sent to someone who has the right

#### Scenario: Expired quote
- **WHEN** a quote is accepted after it expired
- **THEN** acceptance is refused and a fresh quote is offered

### Requirement: Price changes need a new yes
The system SHALL re-estimate at acceptance and refuse the acceptance when the total rose, offering the new quote.

#### Scenario: Price went up
- **WHEN** the provider's estimate at acceptance is higher than the quote
- **THEN** the old quote is refused and the new total is shown for a new yes

### Requirement: Budget is a hard limit for quotes
The system SHALL refuse to accept a quote whose cost or GPU time, added to recorded spend and to accepted quotes still running, would pass the project's budget (or its generation stage budget) for credits or GPU hours.

#### Scenario: Over the budget
- **WHEN** a project has spent $46 of a $50 budget and a $6 quote is accepted
- **THEN** acceptance is refused, naming the budget, the spent amount and the shortfall

#### Scenario: No budget set
- **WHEN** a project has no budget
- **THEN** quotes are accepted without a limit and the quote dialog says no budget is set

### Requirement: Actual cost recorded against the quote
The system SHALL record each run's actual cost and GPU time as reported by the provider next to its quote.

#### Scenario: Actual differs
- **WHEN** a run's reported cost differs from its quote
- **THEN** both figures are shown on the run and the project spend uses the actual cost
