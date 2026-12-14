import json
import os
import uuid
from pathlib import Path
from typing import Annotated, Literal

import pymupdf
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

app = FastAPI(title="Swingtech Exercise API")

# Each upload gets its own folder: data/<id>/original.pdf and data/<id>/meta.json.
# The original is written once and never modified (FR-01).
DATA_DIR = Path(os.environ.get("SWINGTECH_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
MAX_UPLOAD_BYTES = 200 * 1024 * 1024

Category = Literal["names", "addresses", "ssn", "emails", "phones"]


class DocumentInfo(BaseModel):
    id: str
    filename: str
    page_count: int


@app.get("/api/health")
def health() -> dict[str, str]:
    """Simple endpoint the frontend calls to confirm connectivity."""
    return {"status": "ok"}


@app.post("/api/documents", response_model=DocumentInfo, status_code=201)
def upload_document(
    file: Annotated[UploadFile, File()],
    instructions: Annotated[str, Form()] = "",
    categories: Annotated[list[Category], Form()] = [],
) -> DocumentInfo:
    """Receives a PDF and its redaction guidance, validates it and stores the original.

    No processing happens yet; this only accepts the upload.
    """
    instructions = instructions.strip()

    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"The file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
    if not data:
        raise HTTPException(400, "The file is empty.")

    # Trust the file's contents, not its name or content type.
    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass:
                raise HTTPException(400, "Password-protected PDFs are not supported.")
            page_count = doc.page_count
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "The file is not a readable PDF.")
    if page_count == 0:
        raise HTTPException(400, "The PDF has no pages.")

    doc_id = uuid.uuid4().hex
    filename = Path(file.filename or "document.pdf").name  # Stored as metadata only, never used as a path.
    folder = DATA_DIR / doc_id
    folder.mkdir(parents=True)
    (folder / "original.pdf").write_bytes(data)
    meta = {
        "id": doc_id,
        "filename": filename,
        "page_count": page_count,
        "instructions": instructions,
        "categories": sorted(set(categories)),
    }
    (folder / "meta.json").write_text(json.dumps(meta, indent=2))

    return DocumentInfo(id=doc_id, filename=filename, page_count=page_count)
