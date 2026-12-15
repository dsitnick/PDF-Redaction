# PDF Redaction

Locally hosted web app that finds sensitive information in a PDF, lets you review the proposed redactions in the browser, and produces a permanently redacted, verified copy.

- **Frontend:** React, TypeScript, Vite (`frontend/`)
- **Backend:** Python, FastAPI, Uvicorn, PyMuPDF (`backend/`)
- **LLM (optional):** Ollama, running locally

## Requirements

- **Python 3.11+**
- **Node.js 20.19+ or 22.12+** (includes npm), from https://nodejs.org
- **Ollama** with a model, only if you want the automatic scan. Without it the app still works: uploads start with no proposed redactions and you draw boxes by hand.

## Run

From the repository root, with Ollama running and a model pulled (see [Setting up Ollama](#setting-up-ollama)):

```bash
export REDACT_LLM_SCAN=1
export OLLAMA_MODEL=llama3.1     # any model you have pulled
python run.py
```

On macOS/Linux this may be `python3 run.py`. On Windows, use `set` instead of `export`.

**The automatic scan is off unless `REDACT_LLM_SCAN=1` is set.** Without it (or without Ollama), `python run.py` on its own still runs the full app, but uploads start with no proposed redactions and you draw boxes by hand.

The first run creates `backend/.venv` and installs all dependencies. Then it starts:

- Frontend: http://localhost:5173
- Backend: http://127.0.0.1:8000 (interactive API docs at http://127.0.0.1:8000/docs)

Press Ctrl+C to stop both servers.

## Setting up Ollama

```bash
ollama pull llama3.1
ollama serve                     # if the Ollama app isn't already running
```

**macOS 13 (Ventura):** current Ollama needs macOS 14. Use v0.12.4, the last release that supports Ventura:

```bash
mkdir -p ~/ollama-0.12.4 && cd ~/ollama-0.12.4
curl -L -o ollama.tgz https://github.com/ollama/ollama/releases/download/v0.12.4/ollama-darwin.tgz
tar -xzf ollama.tgz
nohup ./ollama serve > serve.log 2>&1 &
./ollama pull llama3.1
```

On Ventura, llama3.1 can crash on the GPU ("model runner has unexpectedly stopped"). Make a CPU-only copy and use that:

```bash
printf 'FROM llama3.1\nPARAMETER num_gpu 0\n' > Modelfile
./ollama create llama3.1-cpu -f Modelfile
export OLLAMA_MODEL=llama3.1-cpu
```

On a CPU, expect roughly 20 to 40 seconds per page per pass.

## Settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `REDACT_LLM_SCAN` | off | `1` runs the automatic scan after each upload |
| `OLLAMA_MODEL` | `llama3.1` | Ollama model used by the scan |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | Where Ollama is running |
| `OLLAMA_TIMEOUT` | `600` | Seconds to wait for one model call |
| `REDACT_DATA_DIR` | `backend/data` | Where uploads and results are stored |

## Using the app

1. **Upload** a PDF, tick the categories to redact (names, addresses, SSNs, emails, phone numbers) and optionally write instructions, such as "Redact witness names but keep plaintiff names."
2. **Review.** Proposed redactions appear as orange boxes on the pages and in the sidebar. Drag on a page to add a box, drag a box to move it, drag its corners to resize it, and press Delete or click Remove to remove it. Approve boxes one at a time or with **Approve all**. Changes save automatically.
3. **Finish.**
   - **Download annotated PDF:** a copy with a standard `/Redact` annotation for every box. Nothing is removed.
   - **Redact approved items:** removes the content under the approved boxes, then verifies the result. If verification passes, **Download redacted PDF** appears. If it fails, nothing is released and the problems are listed; click one to jump to its box.

## How the scan works

1. **Regex** finds SSNs, emails and phone numbers for the ticked categories.
2. **LLM pass**, one call per page, finds names and addresses. Each one found is searched for on every page, and later pages are told which are already known.
3. **Instructions pass**, only when instructions were written, one call per page. The LLM marks each candidate redact or keep in context and can add items the instructions ask for.

Everything is placed on the page by searching for its exact text, so anything the model invents is dropped.

## Tests and sample outputs

From `backend/`:

```bash
.venv/bin/python -m unittest discover -s tests -t .   # about 20 seconds
.venv/bin/python -m tools.make_sample_outputs         # writes samples/output/
```

The tests use the sample PDFs and their expected results in `samples/*.json`. They check:
- the regex pass finds every expected SSN, email and phone number, and nothing else;
- model output that isn't on the page is dropped, and candidates the model skips stay redacted;
- redacted text can't be extracted, no overlay is left, retained text and the position of every other word are unchanged, and metadata is removed;
- verification passes on correct output and fails on the original and on text that is only covered by black boxes.

The LLM passes need a running model, so they are not part of the automated tests.

`tools.make_sample_outputs` writes `<name>-annotated.pdf` (red `/Redact` marks, nothing removed) and `<name>-redacted.pdf` (verified) for every sample, using each sample's expected redactions as the approved list.

## Where files are stored

Each upload gets a folder `backend/data/<id>/`:

| File | Contents |
| --- | --- |
| `original.pdf` | The upload, never modified |
| `meta.json` | Filename, page count, categories, instructions |
| `scan.json` | Scan status, progress and findings |
| `redactions.json` | The current list of boxes and their status |
| `annotated.pdf` | Copy with `/Redact` annotations, made on download |
| `final.pdf` | Redacted copy, kept only if verification passed |
| `apply.json` | Redaction status and verification result |

`backend/data/` is in `.gitignore`. Nothing deletes it automatically.

## Project layout

```
backend/
  app/main.py        API: upload, pages, redactions, scan, apply, downloads
  app/scanner.py     Detection: regex, LLM and instructions passes
  app/llm.py         LLM client (Ollama); swap providers by adding a class
  app/redactor.py    Annotated copy, permanent redaction, verification
  tests/             Automated tests (unittest)
  tools/             make_sample_outputs: annotated and redacted sample PDFs
  requirements.txt   Python dependencies
frontend/
  src/App.tsx                     Upload screen and review screen
  src/components/UploadForm.tsx   Upload form
  src/components/ReviewView.tsx   Review screen and sidebar
  src/components/PageView.tsx     One page with its boxes
  src/components/FinishPanel.tsx  Redact, verification and downloads
  src/api.ts                      Backend API client
samples/             Synthetic test PDFs with expected results (see samples/README.md)
  output/            Generated annotated and redacted copies
run.py               Installs dependencies and starts both servers
```

During development, the Vite dev server forwards every request under `/api` to the backend on port 8000, so the frontend uses relative URLs and needs no CORS setup.

## Notes

- PyMuPDF is pinned to 1.28.2. Versions 2.0 to 2.2 shift the rest of a line to the left after redacting text in it.
- Uploads are read fully into memory.
