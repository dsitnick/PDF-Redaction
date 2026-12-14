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
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import redactor
from .llm import OllamaClient
from .scanner import scan_document

logger = logging.getLogger(__name__)

# Each upload gets its own folder: data/<id>/original.pdf and data/<id>/meta.json.
# The original is written once and never modified (FR-01).
DATA_DIR = Path(os.environ.get("SWINGTECH_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
MAX_UPLOAD_BYTES = 10 * 1024 * 1024 * 1024

# The LLM scan is off for now: uploads behave as if it found nothing.
# Set SWINGTECH_LLM_SCAN=1 to turn it back on (needs Ollama running).
LLM_SCAN_ENABLED = os.environ.get("SWINGTECH_LLM_SCAN") == "1"

# Page images are rendered at 2x (144 dpi) so they stay sharp on high-DPI screens.
PAGE_IMAGE_DPI = 144



def fail_interrupted_scans() -> None:
    """Scans and redaction runs happen inside the server process, so a restart stops them.
    Mark those as failed instead of leaving them running forever."""
    for name, running in (("scan.json", "scanning"), ("apply.json", "applying")):
        for path in DATA_DIR.glob(f"*/{name}"):
            try:
                if json.loads(path.read_text()).get("status") == running:
                    write_json(path, {"status": "failed", "error": "This was interrupted because the backend restarted."})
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


def write_json(path: Path, data: object) -> None:
    # Temp file and rename: the UI polls status files while they are being updated.
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(path)


def write_scan(folder: Path, result: dict) -> None:
    write_json(folder / "scan.json", result)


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
    write_json(folder / "redactions.json", [r.model_dump() for r in redactions])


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
    if read_apply(folder).get("status") == "applying":
        raise HTTPException(409, "Wait for the redaction to finish before making changes.")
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
    # Any earlier redacted PDF no longer matches the list.
    (folder / "apply.json").unlink(missing_ok=True)
    (folder / "final.pdf").unlink(missing_ok=True)
    return cleaned



# ---------------------------------------------------------------------------
# Annotated copy, permanent redaction and verification (FR-03, FR-05, FR-06)
# ---------------------------------------------------------------------------


def read_apply(folder: Path) -> dict:
    path = folder / "apply.json"
    if not path.is_file():
        return {"status": "none"}
    return json.loads(path.read_text())


def download_name(folder: Path, suffix: str) -> str:
    stem = Path(json.loads((folder / "meta.json").read_text())["filename"]).stem
    return f"{stem}-{suffix}.pdf"


@app.get("/api/documents/{doc_id}/annotated.pdf")
def get_annotated(doc_id: str) -> FileResponse:
    """A copy of the original with a /Redact annotation for every current redaction,
    approved or not. The content underneath is untouched (FR-03)."""
    folder = document_folder(doc_id)
    redactor.annotate(folder / "original.pdf", folder / "annotated.pdf", read_redactions(folder))
    return FileResponse(folder / "annotated.pdf", media_type="application/pdf", filename=download_name(folder, "annotated"))


@app.post("/api/documents/{doc_id}/apply", status_code=202)
def start_apply(doc_id: str, background_tasks: BackgroundTasks) -> dict:
    """Starts permanently removing the approved redactions. Poll GET .../apply for progress."""
    folder = document_folder(doc_id)
    if read_apply(folder).get("status") == "applying":
        raise HTTPException(409, "Redaction is already running.")
    approved = [r for r in read_redactions(folder) if r.status == "approved"]
    if not approved:
        raise HTTPException(422, "Approve at least one redaction first.")
    status = {"status": "applying", "progress": {"step": "Starting", "done": 0, "total": 1}}
    write_json(folder / "apply.json", status)
    (folder / "final.pdf").unlink(missing_ok=True)
    background_tasks.add_task(run_apply, folder, approved)
    return status


def run_apply(folder: Path, approved: list[Redaction]) -> None:
    def progress(step: str, done: int, total: int) -> None:
        write_json(folder / "apply.json", {"status": "applying", "progress": {"step": step, "done": done, "total": total}})

    final = folder / "final.pdf"
    try:
        redactor.apply(folder / "original.pdf", final, approved, progress)
        result = redactor.verify(final, approved, progress)
    except Exception as exc:
        logger.exception("Redaction failed for %s", folder.name)
        final.unlink(missing_ok=True)
        write_json(folder / "apply.json", {"status": "failed", "error": f"Redaction failed: {exc}"})
        return

    if not result.passed:
        # Never offer a file that failed verification (FR-06).
        final.unlink(missing_ok=True)
        logger.warning("Verification failed for %s: %d problem(s)", folder.name, len(result.failures))
    write_json(folder / "apply.json", {"status": "done", "verification": asdict(result)})


@app.get("/api/documents/{doc_id}/apply")
def get_apply(doc_id: str) -> dict:
    """Status of the last redaction run: none, applying, done (with verification) or failed."""
    return read_apply(document_folder(doc_id))


@app.get("/api/documents/{doc_id}/redacted.pdf")
def get_redacted(doc_id: str) -> FileResponse:
    """The permanently redacted PDF, only once it has passed verification."""
    folder = document_folder(doc_id)
    status = read_apply(folder)
    final = folder / "final.pdf"
    if status.get("status") != "done" or not status["verification"]["passed"] or not final.is_file():
        raise HTTPException(409, "There is no verified redacted PDF for the current redactions.")
    return FileResponse(final, media_type="application/pdf", filename=download_name(folder, "redacted"))
