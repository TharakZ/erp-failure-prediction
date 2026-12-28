"""Explains a prediction: fact sheet -> LLM -> validator (retry once) -> template fallback."""
import time

from .client import OllamaClient
from .prompts import SCHEMA, SYSTEM, fact_sheet, retrieval_query, user_prompt
from .retriever import Retriever
from .validator import template_explanation, validate


class Explainer:
    def __init__(self, profile, client: OllamaClient | None = None, use_llm: bool = True):
        self.profile = profile
        self.client = client or OllamaClient()
        self.llm_ok = use_llm and self.client.available()
        self.retriever = Retriever(profile.runbooks, self.client if self.llm_ok else None)

    def explain(self, prediction: dict, drivers: list[dict], log_lines: list[str]) -> dict:
        runbook = self.retriever.search(retrieval_query(drivers, log_lines), k=2)
        actions = self.retriever.actions_for(runbook[0]["source"]) if runbook else []
        facts = fact_sheet(self.profile, prediction, drivers, log_lines, runbook, actions)
        meta = {"source": "template", "attempts": 0, "problems": [], "runbook": [r["source"] for r in runbook],
                "retrieval": self.retriever.mode}
        t0 = time.time()
        if self.llm_ok:
            problems = None
            for attempt in (1, 2):
                try:
                    out, m = self.client.chat_json(SYSTEM, user_prompt(facts, problems), SCHEMA)
                except Exception as e:
                    meta["problems"] = [f"LLM error: {e}"[:200]]
                    break
                meta.update(m)
                meta["attempts"] = attempt
                problems = validate(out, facts)
                if not problems:
                    meta.update(source="llm", problems=[], latency_total_s=round(time.time() - t0, 2))
                    return {"explanation": out, "facts": facts, "meta": meta}
                meta["problems"] = problems
        meta["latency_total_s"] = round(time.time() - t0, 2)
        return {"explanation": template_explanation(facts), "facts": facts, "meta": meta}
