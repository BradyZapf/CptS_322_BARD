# Behaviour spec. If the behaviour should change, change the requirement first (as a team),
# then this file.
@NFR-01 @NFR-06 @S2-E
Feature: The archive and config folders are private to the user
  As a student on a possibly shared computer
  I want my coursework archive and the folder holding my Canvas token to be mine alone
  So that no other user can read my coursework or my token.

  Scenario: A fresh sync makes a private archive
    Given I have never synced before
    When I run a sync
    Then the archive folder is readable by my account only

  Scenario: An older, looser archive is tightened
    Given an older Canvas Getter left my archive folder readable by other users
    When I run a sync
    Then the system tightens the archive folder so only I can read it
    And the system tells me it did so, once

  Scenario: An already private folder is left alone
    Given my archive folder is already readable by my account only
    When I run a sync
    Then the system changes nothing about it
    And the system says nothing about permissions
