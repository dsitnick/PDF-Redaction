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
- First, the LLM reads the redaction instructions, and checks which of the checked redactions (SSNs, emails) could be affected by the redaction instructions.
- The processor then scans using regex to find SSNs, email addresses, and phone numbers. For each of these, if the redaction instructions are irrelevant, then those regex matches are used directly. Otherwise, the redactions will be checked through the LLM, and so the LLM is only used for validation on these candidates.
- Names, addresses, and all other redactions based on the instructions will be entirely handled through the LLM. Previously identified entities will be cached and used for deterministic detection of subsequent occurrences, reducing redundant LLM inference. Contextual validation will still be performed where necessary.
- When the processor runs, a new folder is created to store the original PDF, as well as the working copy for the candidate output, and separately, the final copy which is available for download
- The processor simply outputs, for each page, a page number, and a list of redactions, including the text, and a quad which PyMuPDF then uses to apply the redactions to the PDFs later.