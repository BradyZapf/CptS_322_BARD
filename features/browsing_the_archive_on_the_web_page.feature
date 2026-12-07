# Behaviour spec. If the behaviour should change, change the requirement first (as a team),
# then this file.
@NFR-05 @FR-04 @FR-05 @FR-06 @S3-11
Feature: Browsing the archive on the web page
  As a student browsing my archive
  I want the local page to be easier to read and get around
  So that I can find what I need quickly without knowing how the archive is laid out on disk.

  Scenario: Courses at a glance
    Given an archive with two synced courses
    When I open the page
    Then I see each course's name and code, its item count and when it was last synced

  Scenario: What each item is and whether it was saved
    Given a course with an assignment, a file and a blocked file
    When I open the course
    Then each item shows its type, the assignment shows its due date in my timezone, and the blocked file shows its status and reason

  Scenario: Finding a word and narrowing the results
    Given a search that matches a word in an item
    When I look at the results
    Then the word is highlighted in the snippet and I can filter the results by course
