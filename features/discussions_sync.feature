# Behaviour spec. If the behaviour should change, change the requirement first (as a team),
# then this file.
@FR-03 @S73
Feature: Discussions sync
  As a student
  I want my course and group discussions downloaded with their replies,
  So that my archive holds the whole conversation, not just my own posts.

  Scenario: A course topic with nested replies
    Given a course discussion topic with replies, and replies to those replies
    When I run a download
    Then the archive holds the topic's own message
    And every reply is saved, kept in its thread
    And a phrase only a classmate wrote is found by search

  Scenario: A group discussion
    Given the student is in a group with its own discussion topic
    When I run a download
    Then the archive holds that group topic and its replies
    And the saved topic says which group it came from

  Scenario: A topic that hides replies until you post
    Given a course discussion topic whose replies are hidden until the student posts
    When I run a download
    Then the archive still holds the topic's own message
    And the coverage report records the topic's replies as blocked, with a reason
    And the rest of the course still syncs

  Scenario: Announcements are not synced twice
    Given a course whose announcement is also a discussion topic
    When I run a download
    Then the announcement is saved once, as an announcement, not again as a discussion
