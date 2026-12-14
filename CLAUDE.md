# Development Guidelines

- Implement only the currently requested feature.
- Do not refactor unrelated code.
- Discuss new dependencies and architectural changes before introducing them.
- Do not commit or push changes.
- Summarize modified files and technical decisions.
- Identify assumptions and known limitations.

# Functional Requirements

FR-01: Document Ingestion
Allow users to upload a PDF document.
Support multi-page PDFs.
Preserve the original document.
FR-02: Automated Sensitive Content Detection
Automatically identify sensitive information based on user-provided redaction instructions.
Support names, addresses, Social Security numbers, email addresses and phone numbers.
Support contextual rules and exceptions, such as "Redact witness names but retain plaintiff names."
FR-03: Reversible Redaction
Automatically identify and mark the precise locations of sensitive content.
Generate standard PDF redaction annotations (/Subtype /Redact).
Preserve underlying content until redactions are approved.
FR-04: Review Interface
Provide a browser-based interface for reviewing proposed redactions.
Allow users to add, modify and remove redaction marks.
Support individual or bulk approval.
Do not require users to download and re-upload documents between processing stages.
FR-05: Permanent Redaction
Permanently remove approved sensitive content.
Ensure redacted information cannot be recovered through ordinary text extraction or removal of visual overlays.
Allow users to download the resulting PDF.
FR-06: Verification
Implement a mechanism to verify that approved sensitive content has been removed.
Report verification failures rather than silently releasing potentially unsafe documents.
FR-07: Processing Status
Display document processing progress.
Provide meaningful error messages when processing fails.