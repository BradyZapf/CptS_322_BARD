# Behaviour spec. If the behaviour should change, change the requirement first (as a team),
# then this file.
@FR-02 @FR-04 @NFR-06 @NFR-07 @S3-14
Feature: First-run setup and automatic sync
  As a student setting up Canvas Getter
  I want to choose a read-only archive scope and optionally keep it current unattended
  So that my archive stays current without repeated setup or unnecessary downloads.

  Scenario: Count a course's files the way sync does
    Given a connected student with courses from current and completed terms
    When the student starts setup
    Then each course shows the file count and total size sync would download
    And a course that posts files only through modules is not shown as empty
    And a course whose content is unavailable is shown as unknown rather than zero

  Scenario: Measure download speed from one file the student chose to sync
    Given a connected student who allows the setup speed probe
    When Canvas Getter measures the download speed
    Then it downloads only the smallest file the student's choices would sync
    And it downloads no file from a course or part the student did not choose
    And declining the probe keeps a rough estimate with no download

  Scenario: Save a selected sync scope
    Given a connected student who selects one course and selected content parts
    When the student saves setup choices
    Then later syncs request only that course and those parts
    And an old configuration without choices still syncs every active course

  Scenario: Report a selected course Canvas no longer returns
    Given a student selected a course that is no longer active in Canvas
    When Canvas Getter syncs
    Then the coverage result says that course was missed and why

  Scenario: Schedule a quiet sync without exposing a token
    Given a connected student enables daily automatic sync
    When Canvas Getter writes the current platform's scheduler entry
    Then it invokes the absolute interpreter with "-m canvas_getter sync --quiet"
    And no scheduler entry or log contains the Canvas token
    And a second overlapping sync reports "already running"
