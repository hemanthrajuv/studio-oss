# model-recommendations Specification

## Purpose

Suggests which model to use for each kind of shot, starting from public benchmark scores and moving toward what the team actually approves, and always explains why.

## Requirements

### Requirement: Ranking per scenario
The system SHALL rank, for each scenario, the models the company can use, showing for each its benchmark score, team rating with the number of verdicts, blended score, approval rate, average cost and time per output, and a reason.

#### Scenario: Open model picks
- **WHEN** a maker opens Model picks and chooses "character close-up"
- **THEN** a ranked table shows each model's benchmark score, team rating and votes, blended score, approval rate, cost and time

### Requirement: Starts from benchmarks, moves to the team
The system SHALL compute the blended score as the benchmark score weighted by a factor that falls from 1 toward 0.3 as the team's verdicts for that model and scenario grow, and the team rating weighted by the rest; the formula is shown on the page.

#### Scenario: No verdicts yet
- **WHEN** a model has no verdicts for a scenario
- **THEN** its blended score equals its benchmark score

#### Scenario: Many verdicts
- **WHEN** a model has 150 or more verdicts for a scenario
- **THEN** its blended score is 30% benchmark and 70% team rating

### Requirement: Team rating from verdicts
The system SHALL compute a model's team rating for a scenario as the share of approvals among the latest human verdicts on outputs made with that model for shots of that scenario, averaged with the model's arena win probability against the scenario's other models once it has at least 20 decisive arena votes in that scenario.

#### Scenario: Rejection lowers rating
- **WHEN** a director rejects a close-up made with a model
- **THEN** that model's team rating for close-ups reflects the new rejection on the next view

#### Scenario: Arena votes count
- **WHEN** a model has 25 decisive arena votes for close-ups with a 70% win probability and a 50% approval rate
- **THEN** its team rating for close-ups is 60% and the ranking shows its arena rating and interval

### Requirement: Suggested model fits the project
The system SHALL suggest the highest-scoring model that is enabled for the company and whose licence fits the project's intended use, and SHALL show the suggestion on the shot and take pages with a link to the ranking.

#### Scenario: Research-only model
- **WHEN** the top-scoring model is research-only and the project is client work
- **THEN** the next model whose licence fits is suggested, and the ranking explains why the top one was skipped
