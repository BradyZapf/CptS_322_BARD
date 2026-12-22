# Behaviour spec. If the behaviour should change, change the requirement first (as a team),
# then this file.
#
# The team chose a read-only stdio MCP connector (issue #75): the user's own AI app starts Canvas Getter
# itself and talks to it over a pipe, so there is no network port and no access token on this
# path. These scenarios describe that connector. They replace the earlier HTTP+token wording,
# which the previous note asked the team to reword before anyone built FR-09.
@FR-09 @S2-E
Feature: My own AI tool reading the archive
  As a student running my own AI tool
  I want it to read my archive directly over a pipe
  So that I do not have to paste anything myself.

  Scenario: Listing the courses in the archive
    Given my archive holds two downloaded courses
    When my AI tool asks the connector to list my courses
    Then the connector returns both courses with their names

  Scenario: Reading one document from the archive
    Given my archive holds an assignment
    When my AI tool asks the connector to read that document by its path
    Then the connector returns the text of that document

  Scenario: A request for something outside the archive
    Given my archive holds my coursework
    When my AI tool asks the connector to read a path outside the archive
    Then the connector refuses the request
    And the connector returns no content

  Scenario: The connector never writes
    Given my archive holds my coursework
    When my AI tool uses every connector tool
    Then nothing in the archive is created, changed or deleted
