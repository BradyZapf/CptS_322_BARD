# Behaviour spec. If the behaviour should change, change the requirement first (as a team),
# then this file.
@FR-11 @S3-13
Feature: Searching by meaning
  As a student
  I want to search my archive by meaning, not only by exact words
  So that a question finds the passage that answers it even when no word matches.

  Scenario: A question with no word in common with the answer
    Given search by meaning is installed and my archive has been synced
    And an announcement says "Exam 1 is on Oct 12"
    When I search for "when is the midterm"
    Then the results include that announcement
    And the result says it matched by similar meaning
    And it names the course and item it came from

  Scenario: Exact words still come first
    Given search by meaning is installed and my archive has been synced
    And a page contains the words "lab notebook"
    When I search for "lab notebook"
    Then that page is the first result

  Scenario: A question the archive cannot answer
    Given search by meaning is installed and my archive has been synced
    And my archive contains nothing about parking permits
    When I search for "where to buy a parking permit"
    Then the system reports that nothing in the archive matches

  Scenario: Search by meaning is not installed
    Given search by meaning is not installed
    When I search for "Oct 12"
    Then I get the keyword results as before
    And one line says search by meaning is off and how to turn it on

  Scenario: The model is downloaded only when I ask
    Given search by meaning is installed but the model is not downloaded
    When I sync or search
    Then nothing is downloaded
    And I am told to run "bard semantic download" once
