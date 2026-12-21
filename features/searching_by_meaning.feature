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

  Scenario: The model is not downloaded yet
    Given the search-by-meaning model is not downloaded yet
    When I search for "Oct 12"
    Then I get the keyword results as before
    And one line says search by meaning is not ready yet and how to get it

  Scenario: Setup downloads the model once
    Given I have just connected my Canvas account in first-time setup
    And the search-by-meaning model is not downloaded
    When I go through setup
    Then the model downloads once, with its progress shown
    And if the download fails, syncing still works and I can retry it
