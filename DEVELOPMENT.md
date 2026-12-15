# Tech Stack

## Frontend

- React
- TypeScript
- Vite

## Backend

- Python
- FastAPI
- Uvicorn
- PyMuPDF
- Ollama

# Architecture

![Architecture diagram](<docs/Architecture Diagram.png>)

- Frontend upload sends out the PDF to the backend, along with redaction toggles, additional redaction instructions (through text)
- On the backend, the file gets sent over to the processor. For now, it runs one job at a time in the background of the server. This will be expanded to include a proper job queue and worker pool
- The processor uses PyMuPDF for reading operations. PyMuPDF is also what applies the redactions, so swapping it out would mean replacing that part too. It's pinned to 1.28.2 due to a text overflow bug
- We'll use Ollama currently for local LLM processing, but with the capability to easily swap it out for a different LLM API
- The processor then scans using regex to find SSNs, email addresses, and phone numbers to automatically find candidates
- The LLM is then used to scan for names/addresses, page by page. Each match is then searched for throughout the entire document for additional matches. Instead of modifying ahead of the LLM, each page just tells the LLM which matches it already knows about, so it only has to report new ones
- Then, if special instructions are present, it does a pass to apply those, which could include removing or modifying existing matches, or adding other matches. If the LLM skips over a match, it stays redacted, so a mistake doesn't leak anything
- Since the LLM only returns text, the processor calculates the rects corresponding to the text's bounding box. If a box isn't found, this entry is thrown out
- The processor simply outputs, for each page, a page number, and a list of redactions, including the text, and a box for each line of text it covers. This list of redactions is the working copy for the candidate output. The annotated PDF (with the standard redaction annotations) is generated from it when needed
- The user reviews the redactions in the browser, where they can add, change, remove and approve them, without ever downloading anything in between
- The processor then double checks the result to make sure none of the redacted text can still be pulled out. If it can, the file isn't made available for download, and the user is shown what went wrong so they can fix it
- The final copy is stored separately and is what's available for download
- If the server restarts partway through processing, that job is marked as failed rather than being left hanging
