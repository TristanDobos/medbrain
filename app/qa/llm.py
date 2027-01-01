"""Minimal client for Ollama's structured output."""

import json

import httpx

from app.config import settings


class ModelError(Exception):
    """The model could not be reached or did not return JSON."""


class OllamaClient:
    def __init__(self, url: str | None = None, model: str | None = None, timeout: float | None = None):
        self.url = (url or settings.ollama_url).rstrip("/")
        self.model = model or settings.ollama_model
        self.timeout = timeout or settings.ollama_timeout

    def complete(self, system: str, user: str, schema: dict) -> dict:
        request = {
            "model": self.model,
            "stream": False,
            "think": False,
            "format": schema,
            "options": {"temperature": 0, "seed": 0, "num_ctx": 16384},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        try:
            # trust_env=False: never send patient facts through a proxy.
            with httpx.Client(timeout=self.timeout, trust_env=False) as client:
                response = client.post(f"{self.url}/api/chat", json=request)
            response.raise_for_status()
            return json.loads(response.json()["message"]["content"])
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise ModelError(type(error).__name__) from error
