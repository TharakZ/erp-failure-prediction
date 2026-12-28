"""Retrieves the most relevant runbook sections for a prediction (retrieval-augmented generation,
Lewis et al., 2020). Uses Ollama embeddings when available, otherwise TF-IDF similarity."""
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer


def load_sections(folder: Path) -> list[dict]:
    sections = []
    for md in sorted(Path(folder).glob("*.md")):
        title, buf = md.stem, []
        for line in md.read_text().splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
            elif line.startswith("## ") and buf:
                sections.append({"source": md.name, "title": title, "text": "\n".join(buf).strip()})
                buf = [line]
            else:
                buf.append(line)
        if "".join(buf).strip():
            sections.append({"source": md.name, "title": title, "text": "\n".join(buf).strip()})
    return sections


class Retriever:
    def __init__(self, folder: Path | None, client=None):
        self.sections = load_sections(folder) if folder and Path(folder).exists() else []
        self.client, self.vectors, self.mode = client, None, "none"
        if not self.sections:
            return
        docs = [f"{s['title']}\n{s['text']}" for s in self.sections]
        if client is not None:
            try:
                self.vectors = np.array(client.embed(docs))
                self.mode = "embeddings"
            except Exception:
                self.vectors = None
        if self.vectors is None:
            self.tfidf = TfidfVectorizer(stop_words="english", ngram_range=(1, 2)).fit(docs)
            self.vectors = self.tfidf.transform(docs)
            self.mode = "tfidf"

    def actions_for(self, source: str, limit: int = 4) -> list[str]:
        for sec in self.sections:
            if sec["source"] == source and sec["text"].lstrip().startswith("## Actions"):
                items = [l.split(".", 1)[1].strip() for l in sec["text"].splitlines() if l[:1].isdigit() and "." in l]
                return items[:limit]
        return []

    def search(self, query: str, k: int = 2) -> list[dict]:
        if not self.sections:
            return []
        if self.mode == "embeddings":
            try:
                q = np.array(self.client.embed([query])[0])
                sims = self.vectors @ q / (np.linalg.norm(self.vectors, axis=1) * np.linalg.norm(q) + 1e-9)
            except Exception:
                return []
        else:
            sims = (self.vectors @ self.tfidf.transform([query]).T).toarray().ravel()
        out, seen = [], set()
        for i in np.argsort(-sims):          # best section per runbook, k runbooks
            if sims[i] <= 0 or len(out) >= k:
                break
            if self.sections[i]["source"] in seen:
                continue
            seen.add(self.sections[i]["source"])
            out.append({**self.sections[i], "score": round(float(sims[i]), 3)})
        return out
