

# Architectural Decisions

- Structured data (SSNs, emails, phone numbers) are first searched deterministically via regex
- Redaction success is checked deterministically
- The redactions.json is the single source of truth for automatic and user-driven edits
- Known names are re-used: the LLM is told which names on a page are already found so it can skip them, and every found name is then matched across the whole document by text search, catching mentions the LLM missed
- Original PDF is preserved and unchanged, while the redacted PDF remains separate
- Using interfaces to make it easier to change LLM from Ollama to something else
- Use FastAPI background tasks for scans, with progress stored in scan.json, which can be queried by the frontend

# Scalability

- Main bottleneck is the LLM. Limited memory CPU and memory
- Need to implement a job queue / worker pool. For many documents, each worker takes a single PDF. For one large document, its pages are split into batches that run on several workers in parallel, and the results are merged into one redactions.json
- Today the processor already works one page at a time, so memory stays flat as documents get longer. Redacting and verifying take seconds even for long documents; the LLM pass is what takes minutes
- Pages with no text are skipped, and names already found are matched by text search instead of asking the LLM again
- Results could be cached by page text plus settings, so rescanning the same document doesn't repeat the LLM calls
- A GPU or hosted model would be much faster than an 8B model on CPU, and only the LLM client class needs to change
- Job status would move from local files to shared storage (e.g. Redis or a database), and document folders to object storage (e.g. S3), so any worker can pick up any job
- With a queue, a failed page batch can be retried on its own instead of rerunning the whole scan
- The review screen loads one page image at a time, so long documents don't load all at once

# Assumptions

- PDFs have a real text layer. Sensitive information is not stored within an image
- One user, running locally. No authentication
- A person reviews every proposed redaction before anything is permanently removed
- The LLM returns text exactly as it appears on the page (whitespace aside), so it can be found again
- English documents with US-style SSNs and phone numbers

# Limitations

- Cannot detect text inside of images. Image content under a box drawn by hand is still removed
- The local model (llama3.1 8B on CPU) is slow and misses partial mentions, like a surname used alone after the full name. On legal_context without instructions, it caught 22 of 26 items
- Instructions are where the small model struggles most. With a short version of the legal_context policy, it caught 18 of 24 items but also redacted 11 of 34 items that should have been kept (party names and attorney contacts), and its extra additions grabbed whole lines. The review step is what catches this
- Instructions are judged one candidate at a time, so rules about the whole set ("only one per page", "people named Morgan") don't work well
- Unusual formats (e.g. a partial number like "555.0143") can slip past regex
- Scans run inside the server process, so a restart marks a running scan as failed and it has to be rerun
- Verification is text-based, so it can't judge whether an unboxed image contains sensitive information

# Security Considerations

- Redaction removes the underlying content (text, image pixels, vector graphics, links, form fields and metadata)
- Every redacted PDF is verified before it can be downloaded, and the download endpoint refuses a file that hasn't passed
- The annotated PDF is a preview with red outlines and all text still present, and it's labelled that way so it isn't mistaken for the redacted copy
- Logs only include document ids, counts and status. Document text or found values are not logged
- The LLM runs locally through Ollama, so document contents aren't sent to a third party
- Uploads are checked to be valid PDFs, and files are stored by generated document id, never by the uploaded filename
- Uploaded documents are kept out of git (backend/data is ignored)
- Not covered: authentication, encryption automatic deletion of old uploads, and protection against malicious PDFs