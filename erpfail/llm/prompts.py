"""Builds the fact sheet and the prompt. The LLM only ever sees this fact sheet: it never
computes numbers itself, it explains numbers the prediction engine already produced."""
import json

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "likely_cause": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "impact": {"type": "string"},
        "actions": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
    },
    "required": ["summary", "likely_cause", "evidence", "impact", "actions", "confidence"],
}

SYSTEM = """You are an ERP site-reliability assistant. You explain failure predictions to support engineers.
Rules:
- Use ONLY the facts in the FACT SHEET. Never invent numbers, metrics, log lines or causes.
- Every number you write must appear in the fact sheet, written the same way.
- Refer to signals by their exact names as given (for example app_mem_ratio).
- "evidence": 2 to 4 short items; each must quote a signal name with its value, or a log line.
- "actions": 2 to 4 concrete steps, most urgent first. Prefer the runbook_actions when they fit the evidence.
- "summary": one plain sentence a manager understands.
- If the facts are weak or contradictory, set confidence to "low".
Answer with JSON only."""


def _r(x, nd=3):
    if x is None:
        return None
    return round(float(x), nd)


def fact_sheet(profile, prediction: dict, drivers: list[dict], log_lines: list[str], runbook: list[dict],
               runbook_actions: list[str] | None = None) -> dict:
    """prediction: risk, p_failure, anomaly, tte_min, tte_signal, alert, components."""
    tte_sig = prediction.get("tte_signal")
    facts = {
        "erp": profile.display_name,
        "risk_score": _r(prediction["risk"], 2),
        "alert_active": bool(prediction.get("alert")),
        "failure_probability_30min": _r(prediction["p_failure"], 2),
        "anomaly_score": _r(prediction["anomaly"], 2),
        "most_affected_component": max(prediction.get("components", {"application": 0}).items(),
                                       key=lambda kv: kv[1])[0],
        "top_drivers": [
            {"signal": d["signal"], "meaning": profile.unit_of(d["signal"]),
             "component": profile.component_of(d["signal"]),
             "current_value": _r(d["value"]), "normal_range": [_r(d["normal_low"]), _r(d["normal_high"])],
             "trend_per_minute": _r(d["trend_per_min"], 4)}
            for d in drivers
        ],
        "recent_log_lines": [line[-220:] for line in log_lines[-6:]],
        "runbook_excerpts": [f"[{r['title']}] {r['text'][:700]}" for r in runbook],
        "best_matching_runbook": runbook[0]["title"] if runbook else None,
        "runbook_actions": runbook_actions or [],
    }
    if tte_sig and prediction.get("tte_min", 120) < 120:
        cap = profile.capacity.get(tte_sig, {})
        facts["forecast_exhaustion"] = {"signal": tte_sig, "label": cap.get("label", tte_sig),
                                        "minutes_until_limit": _r(prediction["tte_min"], 1),
                                        "limit": cap.get("limit")}
    return facts


def user_prompt(facts: dict, problems: list[str] | None = None) -> str:
    text = "FACT SHEET\n" + json.dumps(facts, indent=1) + "\n\nExplain this prediction."
    if problems:
        text += ("\n\nYour previous answer broke these rules; fix them:\n- " + "\n- ".join(problems))
    return text


def retrieval_query(drivers: list[dict], log_lines: list[str]) -> str:
    return " ".join([d["signal"] for d in drivers] + [l[-160:] for l in log_lines[-3:]])
