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

    def __init__(self, model: str | None = None, host: str | None = None, timeout: float | None = None):
        self.model = model or os.environ.get("OLLAMA_MODEL", "llama3.1")
        self.host = (host or os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")).rstrip("/")
        # Seconds per call. A CPU-only model can take minutes on a long page with a long prompt.
        self.timeout = timeout or float(os.environ.get("OLLAMA_TIMEOUT", "600"))

    def complete_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "format": schema,  # Ollama constrains the output to this JSON schema.
            "stream": False,
            "options": {
                "temperature": 0,
                # Ollama's default context (4096 tokens) silently cuts off long prompts, such as a
                # dense page plus its candidates and the instructions; the model then tends to
                # ramble until the timeout. A larger window avoids the cut, and the output cap
                # stops a runaway answer early instead of after many minutes.
                "num_ctx": int(os.environ.get("OLLAMA_NUM_CTX", "8192")),
                "num_predict": int(os.environ.get("OLLAMA_NUM_PREDICT", "3000")),
            },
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
        except TimeoutError as exc:
            raise LLMError(
                f"Ollama took longer than {self.timeout:.0f} seconds to answer. "
                "Set OLLAMA_TIMEOUT higher or use a smaller or faster model."
            ) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise LLMError(f"Ollama took longer than {self.timeout:.0f} seconds to answer.") from exc
            raise LLMError(f"Could not reach Ollama at {self.host}. Is it running?") from exc

        if reply.get("done_reason") == "length":
            raise LLMError("The model's answer hit the output limit (OLLAMA_NUM_PREDICT) before it finished.")
        try:
            return json.loads(reply["message"]["content"])
        except (KeyError, json.JSONDecodeError) as exc:
            raise LLMError("Ollama returned a reply that is not valid JSON.") from exc
