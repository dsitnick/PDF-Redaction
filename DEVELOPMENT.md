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

- Frontend upload sends out the PDF to the backend, along with redaction toggles, additional redaction instructions (through text)
- On the backend, the file gets sent over to the processor. This will be expanded to include a worker pool, but for now, we'll go single worker
- The processor uses PyMuPDF for reading operations, where PyMuPDF could be swapped out easily for another library 
- We'll use Ollama currently for local LLM processing, but with the capability to easily swap it out for a different LLM API
- The processor then scans using regex to find SSNs, email addresses, and phone numbers to automatically find candidates
- The LLM is then used to scan for names/addresses. Each match can then be regex searched throughout the entire document for additional matches, assuming it's possible to modify ahead of the document while the LLM moves through it
- Then, if special instructions are present, it does a pass to apply those, which could include removing or modifying existing matches, or adding other matches
- When the processor runs, a new folder is created to store the original PDF, as well as the working copy for the candidate output, and separately, the final copy which is available for download
- The processor simply outputs, for each page, a page number, and a list of redactions, including the text, and a quad which PyMuPDF then uses to apply the redactions to the PDFs later.
