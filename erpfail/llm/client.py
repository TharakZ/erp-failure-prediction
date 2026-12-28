"""Minimal client for a local Ollama server (https://ollama.com), using structured JSON output."""
import json
import os
import time

import httpx

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
LLM_MODEL = os.getenv("LLM_MODEL", "llama3.2:3b")
EMBED_MODEL = os.getenv("EMBED_MODEL", "nomic-embed-text")


class OllamaClient:
    def __init__(self, url: str = OLLAMA_URL, model: str = LLM_MODEL, embed_model: str = EMBED_MODEL,
                 timeout: float = 120.0):
        self.url, self.model, self.embed_model = url.rstrip("/"), model, embed_model
        self.http = httpx.Client(timeout=timeout)

    def available(self) -> bool:
        try:
            r = self.http.get(f"{self.url}/api/tags", timeout=3)
            names = {m["name"] for m in r.json().get("models", [])}
            return r.status_code == 200 and any(n.startswith(self.model.split(":")[0]) for n in names)
        except Exception:
            return False

    def chat_json(self, system: str, user: str, schema: dict, temperature: float = 0.1) -> tuple[dict, dict]:
        """Returns (parsed JSON, metadata with latency and token counts)."""
        t0 = time.time()
        r = self.http.post(f"{self.url}/api/chat", json={
            "model": self.model, "stream": False, "format": schema,
            "options": {"temperature": temperature, "num_ctx": 4096},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status()
        body = r.json()
        meta = {"latency_s": round(time.time() - t0, 2), "model": self.model,
                "prompt_tokens": body.get("prompt_eval_count"), "output_tokens": body.get("eval_count")}
        if body.get("eval_count") and body.get("eval_duration"):
            meta["tokens_per_s"] = round(body["eval_count"] / (body["eval_duration"] / 1e9), 1)
        return json.loads(body["message"]["content"]), meta

    def embed(self, texts: list[str]) -> list[list[float]]:
        r = self.http.post(f"{self.url}/api/embed", json={"model": self.embed_model, "input": texts})
        r.raise_for_status()
        return r.json()["embeddings"]
