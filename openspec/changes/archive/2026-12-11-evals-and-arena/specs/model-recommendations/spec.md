# Spec Delta

## MODIFIED Requirements

### Requirement: Team rating from verdicts
The system SHALL compute a model's team rating for a scenario as the share of approvals among the latest human verdicts on outputs made with that model for shots of that scenario, averaged with the model's arena win probability against the scenario's other models once it has at least 20 decisive arena votes in that scenario.

#### Scenario: Rejection lowers rating
- **WHEN** a director rejects a close-up made with a model
- **THEN** that model's team rating for close-ups reflects the new rejection on the next view

#### Scenario: Arena votes count
- **WHEN** a model has 25 decisive arena votes for close-ups with a 70% win probability and a 50% approval rate
- **THEN** its team rating for close-ups is 60% and the ranking shows its arena rating and interval
