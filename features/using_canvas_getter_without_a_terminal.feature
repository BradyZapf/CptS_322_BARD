# Behaviour spec. If the behaviour should change, change the requirement first (as a team),
# then this file.
@NFR-05 @FR-01 @FR-02 @FR-05 @FR-06 @FR-10 @S3-10
Feature: Using Canvas Getter without a terminal
  As a student who doesn't use a terminal
  I want to do everything (connect, sync, see what's due, search, erase) from a graphical interface
  So that I can use the app without typing commands.

  Scenario: Connect from the page
    Given the app is installed and not yet connected
    When I start it
    Then a page opens in my browser where I can paste my Canvas token and connect

  Scenario: Sync from the page
    Given I am connected
    When I press Sync on the page
    Then I see live progress and then the coverage report, as the CLI shows today

  Scenario: Erase from the page
    Given I am on the page
    When I choose Erase and confirm
    Then the same checks and the revoke-the-token reminder as `erase` apply
