# Behaviour spec. If the behaviour should change, change the requirement first (as a team),
# then this file.
@FR-06 @FR-04 @S3-12
Feature: Reading scanned files
  As a student whose instructor posts scanned handouts and slides
  I need text pulled out of scanned PDFs (and images of text) on my own computer
  So that search, export and my AI tool can find what's in them, instead of them being "unreadable"

  Scenario: A scanned PDF when OCR is available
    Given a scanned PDF with no text layer and OCR is available
    When I run sync
    Then a .md copy with the recognized text is written beside the original, and search finds a phrase from the scan

  Scenario: A scanned PDF when OCR is not installed
    Given a scanned PDF and OCR is not installed
    When I run sync
    Then the file is still marked unreadable, with a reason saying OCR is not available, and the sync finishes

  Scenario: A scanned PDF that was already read with OCR
    Given a scanned PDF that was already OCR'd and has not changed
    When I run sync again
    Then OCR does not run again and the existing .md is kept
