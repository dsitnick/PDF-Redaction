"""Minimal LLM client. Swap providers by writing another class with the same method."""

import json
import os
import urllib.error
import urllib.request
from typing import Any, Protocol


class LLMError(RuntimeError):
    pass


class LLMClient(Protocol):
    def complete_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        """Returns the model's reply parsed as JSON matching `schema`."""
        ...


class OllamaClient:
    """Talks to a local Ollama server over its HTTP API (no extra Python package needed)."""

    def __init__(self, model: str | None = None, host: str | None = None, timeout: float = 120):
        self.model = model or os.environ.get("OLLAMA_MODEL", "llama3.1")
        self.host = (host or os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")).rstrip("/")
        self.timeout = timeout

    def complete_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "format": schema,  # Ollama constrains the output to this JSON schema.
            "stream": False,
            "options": {"temperature": 0},
        }
        request = urllib.request.Request(
            f"{self.host}/api/chat",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                reply = json.load(response)
        except urllib.error.HTTPError as exc:
            raise LLMError(f"Ollama returned {exc.code}: {exc.read().decode(errors='replace')}") from exc
        except urllib.error.URLError as exc:
            raise LLMError(f"Could not reach Ollama at {self.host}. Is it running?") from exc

        try:
            return json.loads(reply["message"]["content"])
        except (KeyError, json.JSONDecodeError) as exc:
            raise LLMError("Ollama returned a reply that is not valid JSON.") from exc
