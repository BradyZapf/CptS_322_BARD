# Behaviour spec. If the behaviour should change, change the requirement first (as a team),
# then this file.
@FR-06 @FR-04 @S3-12
Feature: Reading scanned files
  As a student whose instructor posts scanned handouts and slides
  I need text pulled out of scanned PDFs (and images of text) on my own computer
  So that search, export and my AI tool can find what's in them, instead of them being "unreadable"

  Scenario: A scanned PDF when OCR is turned on and installed
    Given a scanned PDF with no text layer, OCR is installed and I turned the OCR setting on
    When I run sync
    Then a .md copy with the recognized text is written beside the original, and search finds a phrase from the scan

  Scenario: A scanned PDF when OCR is turned off
    Given a scanned PDF and the OCR setting is off, whether or not OCR is installed
    When I run sync
    Then OCR does not run, the file is marked unreadable with a reason saying OCR is turned off and how to turn it on, and the sync finishes

  Scenario: A scanned PDF when OCR is turned on but not installed
    Given a scanned PDF, the OCR setting is on and OCR is not installed
    When I run sync
    Then the file is still marked unreadable, with a reason saying OCR is not available, and the sync finishes

  Scenario: A scanned PDF that was already read with OCR
    Given a scanned PDF that was already OCR'd and has not changed
    When I run sync again
    Then OCR does not run again and the existing .md is kept
