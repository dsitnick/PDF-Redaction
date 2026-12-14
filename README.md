# Swingtech Exercise

Locally hosted web application.

- **Frontend:** React, TypeScript, Vite (`frontend/`)
- **Backend:** Python, FastAPI, Uvicorn (`backend/`)

## Requirements

Both of these must be installed before running the project:

- **Python 3.10+**
- **Node.js 20.19+ or 22.12+** (includes npm), from https://nodejs.org. The React/Vite frontend cannot run without it.

## Run

From the repository root:

```bash
python run.py
```

On macOS/Linux this may be `python3 run.py`.

The first run creates `backend/.venv` and installs all dependencies. Then it starts:

- Frontend: http://localhost:5173
- Backend: http://127.0.0.1:8000 (interactive API docs at http://127.0.0.1:8000/docs)

The frontend page shows "Backend status: ok" once it reaches the backend. Press Ctrl+C to stop both servers.

## Project layout

```
backend/
  app/main.py        FastAPI app (GET /api/health)
  requirements.txt   Python dependencies
frontend/
  src/               React app
  vite.config.ts     Dev server; proxies /api to the backend
run.py               Installs dependencies and starts both servers
```

During development, the Vite dev server forwards every request under `/api` to the backend on port 8000, so the frontend uses relative URLs and needs no CORS setup.
