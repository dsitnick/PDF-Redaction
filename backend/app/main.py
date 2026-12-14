import json
import logging
import os
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Literal

import pymupdf
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

from .llm import OllamaClient
from .scanner import scan_document

logger = logging.getLogger(__name__)

# Each upload gets its own folder: data/<id>/original.pdf and data/<id>/meta.json.
# The original is written once and never modified (FR-01).
DATA_DIR = Path(os.environ.get("SWINGTECH_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
MAX_UPLOAD_BYTES = 200 * 1024 * 1024

# The LLM scan is off for now: uploads behave as if it found nothing.
# Set SWINGTECH_LLM_SCAN=1 to turn it back on (needs Ollama running).
LLM_SCAN_ENABLED = os.environ.get("SWINGTECH_LLM_SCAN") == "1"

# Page images are rendered at 2x (144 dpi) so they stay sharp on high-DPI screens.
PAGE_IMAGE_DPI = 144



def fail_interrupted_scans() -> None:
    """A scan runs inside the server process, so a restart stops it. Mark those
    scans as failed instead of leaving them "scanning" forever."""
    for path in DATA_DIR.glob("*/scan.json"):
        try:
            if json.loads(path.read_text()).get("status") == "scanning":
                write_scan(path.parent, {"status": "failed", "error": "The scan was interrupted because the backend restarted."})
        except (OSError, json.JSONDecodeError):
            logger.warning("Could not read %s", path)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    fail_interrupted_scans()
    yield


app = FastAPI(title="Swingtech Exercise API", lifespan=lifespan)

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
    background_tasks: BackgroundTasks,
    file: Annotated[UploadFile, File()],
    instructions: Annotated[str, Form()] = "",
    categories: Annotated[list[Category], Form()] = [],
) -> DocumentInfo:
    """Receives a PDF and its redaction guidance, validates it and stores the original.

    When the LLM scan is enabled it runs in the background after the response is sent;
    see GET /api/documents/{id}/scan for its status.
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
    write_redactions(folder, [])
    if LLM_SCAN_ENABLED:
        run_id = uuid.uuid4().hex
        write_scan(folder, {"status": "scanning", "run": run_id})
        background_tasks.add_task(run_scan, folder, run_id, meta["instructions"], meta["categories"])
    else:
        write_scan(folder, {"status": "done", "findings": []})

    return DocumentInfo(id=doc_id, filename=filename, page_count=page_count)


def write_scan(folder: Path, result: dict) -> None:
    # Temp file and rename: the UI polls this file while the scan updates it.
    tmp = folder / "scan.json.tmp"
    tmp.write_text(json.dumps(result, indent=2))
    tmp.replace(folder / "scan.json")


class ScanAbandoned(Exception):
    """scan.json no longer belongs to this run, for example because a restarted
    backend marked it as interrupted while this old process was still finishing."""


def still_current(folder: Path, run_id: str) -> bool:
    try:
        scan = json.loads((folder / "scan.json").read_text())
    except (OSError, json.JSONDecodeError):
        return False
    return scan.get("status") == "scanning" and scan.get("run") == run_id


def run_scan(folder: Path, run_id: str, instructions: str, categories: list[str]) -> None:
    """Runs after the upload response. Writes scan.json with status scanning, done or failed.

    TODO: move to a job queue/worker when processing gets heavier.
    """
    try:
        def progress(step: str, done: int, total: int) -> None:
            if not still_current(folder, run_id):
                raise ScanAbandoned
            write_scan(folder, {"status": "scanning", "run": run_id, "progress": {"step": step, "done": done, "total": total}})

        findings = scan_document(str(folder / "original.pdf"), OllamaClient(), instructions, categories, progress)
        if not still_current(folder, run_id):
            raise ScanAbandoned
        # Each finding becomes a proposed redaction for the review screen.
        write_redactions(
            folder,
            [
                Redaction(
                    id=uuid.uuid4().hex,
                    page=f.page,
                    rects=[tuple(r) for r in f.rects],
                    text=f.text,
                    category=f.category,
                    reason=f.reason,
                    source="scan",
                )
                for f in findings
            ],
        )
        write_scan(folder, {"status": "done", "findings": [asdict(f) for f in findings]})
    except ScanAbandoned:
        logger.info("Scan for %s was abandoned", folder.name)
    except Exception as exc:
        logger.exception("Scan failed for %s", folder.name)
        write_scan(folder, {"status": "failed", "error": str(exc)})


def document_folder(doc_id: str) -> Path:
    """Returns the folder of an uploaded document, or raises 404."""
    folder = DATA_DIR / doc_id
    if not doc_id.isalnum() or not (folder / "original.pdf").is_file():
        raise HTTPException(404, "Document not found.")
    return folder


@app.get("/api/documents/{doc_id}/scan")
def get_scan(doc_id: str) -> dict:
    """Returns the scan status and, once done, its findings."""
    path = document_folder(doc_id) / "scan.json"
    if not path.is_file():
        raise HTTPException(404, "Document not found.")
    return json.loads(path.read_text())


# ---------------------------------------------------------------------------
# Review (FR-04): page images and the editable list of redactions.
# ---------------------------------------------------------------------------

Rect = tuple[float, float, float, float]  # x0, y0, x1, y1 in PDF points, origin top-left


class PageSize(BaseModel):
    width: float
    height: float


class DocumentDetail(DocumentInfo):
    pages: list[PageSize]


class Redaction(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    page: int = Field(ge=1)  # 1-based
    rects: list[Rect] = Field(min_length=1)  # one per line of text, or one drawn box
    text: str = ""  # text under the rects; filled in by the server when empty
    category: str = ""
    reason: str = ""
    source: Literal["scan", "user"] = "user"
    status: Literal["proposed", "approved"] = "proposed"


def write_redactions(folder: Path, redactions: list[Redaction]) -> None:
    # Write to a temp file and rename, so a crash never leaves a half-written list.
    tmp = folder / "redactions.json.tmp"
    tmp.write_text(json.dumps([r.model_dump() for r in redactions], indent=2))
    tmp.replace(folder / "redactions.json")


def read_redactions(folder: Path) -> list[Redaction]:
    path = folder / "redactions.json"
    if not path.is_file():
        return []
    return [Redaction(**r) for r in json.loads(path.read_text())]


@app.get("/api/documents/{doc_id}", response_model=DocumentDetail)
def get_document(doc_id: str) -> DocumentDetail:
    """Document info plus each page's size in points, so the UI can place boxes on page images."""
    folder = document_folder(doc_id)
    meta = json.loads((folder / "meta.json").read_text())
    with pymupdf.open(folder / "original.pdf") as doc:
        pages = [PageSize(width=p.rect.width, height=p.rect.height) for p in doc]
    return DocumentDetail(id=doc_id, filename=meta["filename"], page_count=len(pages), pages=pages)


@app.get("/api/documents/{doc_id}/pages/{page_number}/image")
def get_page_image(doc_id: str, page_number: int) -> Response:
    """Renders one page of the original PDF as a PNG (pages are numbered from 1)."""
    folder = document_folder(doc_id)
    with pymupdf.open(folder / "original.pdf") as doc:
        if not 1 <= page_number <= doc.page_count:
            raise HTTPException(404, "Page not found.")
        png = doc[page_number - 1].get_pixmap(dpi=PAGE_IMAGE_DPI).tobytes("png")
    # The original never changes, so the browser may cache the image.
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/documents/{doc_id}/redactions", response_model=list[Redaction])
def get_redactions(doc_id: str) -> list[Redaction]:
    return read_redactions(document_folder(doc_id))


@app.put("/api/documents/{doc_id}/redactions", response_model=list[Redaction])
def put_redactions(doc_id: str, redactions: list[Redaction]) -> list[Redaction]:
    """Replaces the whole list. The UI sends it after every add, edit, removal or approval.

    Rects are normalized and clipped to the page, and any redaction sent without
    text gets the text found under its rects, so the list always shows what a box covers.
    """
    folder = document_folder(doc_id)
    if len({r.id for r in redactions}) != len(redactions):
        raise HTTPException(422, "Redaction ids must be unique.")

    cleaned = []
    with pymupdf.open(folder / "original.pdf") as doc:
        for r in redactions:
            if r.page > doc.page_count:
                raise HTTPException(422, f"Redaction {r.id} is on page {r.page}, but the document has {doc.page_count}.")
            page = doc[r.page - 1]
            rects = []
            for x0, y0, x1, y1 in r.rects:
                rect = pymupdf.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)) & page.rect
                if not rect.is_empty:
                    rects.append(tuple(round(v, 2) for v in rect))
            if not rects:
                continue  # Box was entirely off the page.
            text = r.text
            if not text.strip():
                text = " ".join(" ".join(page.get_textbox(pymupdf.Rect(rect)).split()) for rect in rects).strip()
            cleaned.append(r.model_copy(update={"rects": rects, "text": text}))

    write_redactions(folder, cleaned)
    return cleaned
