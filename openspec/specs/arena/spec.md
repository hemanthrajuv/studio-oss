# arena Specification

## Purpose

Lets the team compare two outputs for the same input side by side without knowing which prompt, model or take made them, and turns those votes into ratings with honest confidence intervals.

## Requirements

### Requirement: Arena pools
The system SHALL let a lead create an arena pool for one subject (a prompt key, a scenario's models, or a shot's takes) with two or more contenders, and SHALL fill it with battles: pairs of outputs from two contenders for the same input, taken from eval runs, online runs or two-take pairs.

#### Scenario: Pool from an eval run
- **WHEN** a lead opens a finished eval run of candidate v7 against live v6 and chooses "Compare in arena"
- **THEN** a pool for that prompt holds one battle per case, pairing v7's and v6's outputs

### Requirement: Blind battles
The system SHALL show a voter a battle's input and its two outputs with the sides shuffled per voter and with no contender name, prompt version, model, author, score or cost, until that voter has voted on that battle.

#### Scenario: Identities hidden
- **WHEN** an artist opens the next battle in a pool
- **THEN** they see "Left" and "Right" outputs and the input only, and the page and its API response carry no contender identity

#### Scenario: Reveal after voting
- **WHEN** the artist votes
- **THEN** both contenders' identities are shown for that battle

### Requirement: Vote, skip or both bad
The system SHALL accept one vote per voter per battle: left, right, skip, or both bad with a reason from a list and an optional note; skips do not count toward ratings and a vote cannot be changed.

#### Scenario: Both bad
- **WHEN** a director marks a battle "both bad" with reason "looks at the lens"
- **THEN** the vote is stored with the reason, neither contender gains a win, and each contender's both-bad count rises

#### Scenario: Second vote refused
- **WHEN** a voter tries to vote again on a battle they already voted on
- **THEN** the vote is refused and the first vote stands

### Requirement: Voters anonymised from each other
The system SHALL hide other people's votes, counts and notes on a battle from a voter until that voter has voted or skipped it, and SHALL not show any voter's name next to a vote before that point.

#### Scenario: Before voting
- **WHEN** a reviewer opens a battle two colleagues have voted on
- **THEN** they see no tally, names or notes for it

#### Scenario: After voting
- **WHEN** the reviewer has voted
- **THEN** they see the tally and, in a team workspace, who voted which way

### Requirement: Ratings with confidence intervals
The system SHALL rate a pool's contenders with a Bradley-Terry model over decisive votes and SHALL show each contender's rating, 95% confidence interval, wins, losses, both-bad count and vote count.

#### Scenario: Leaderboard
- **WHEN** a lead opens a pool with 60 decisive votes over three models
- **THEN** each model shows its rating with an interval bar, wins, losses, both-bad count and vote count, ordered by rating

### Requirement: Significant arena win
The system SHALL call a contender's win over another significant when the 95% confidence interval of their rating difference excludes zero, there are at least 30 decisive votes between them, and the votes come from at least the required number of distinct voters.

#### Scenario: Too few voters
- **WHEN** a candidate leads live with 45 decisive votes, all from one person in a team workspace of five
- **THEN** the result is shown as not yet significant, naming the voter shortfall

### Requirement: Both-bad reasons reach rejection patterns
The system SHALL count each "both bad" vote's reason toward the rejection cluster of each output's prompt, linking the battle as an example.

#### Scenario: Cluster grows from the arena
- **WHEN** three battles are marked "both bad" for "looks at the lens"
- **THEN** the "looks at the lens" cluster of each output's prompt counts them with links to the battles
