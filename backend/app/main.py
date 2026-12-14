from fastapi import FastAPI

app = FastAPI(title="Swingtech Exercise API")


@app.get("/api/health")
def health() -> dict[str, str]:
    """Simple endpoint the frontend calls to confirm connectivity."""
    return {"status": "ok"}
