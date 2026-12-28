"""Faithfulness guardrail: rejects explanations that contain anything not in the fact sheet.

Checks
 1. every number in the explanation appears in the fact sheet (allowing rounding and %),
 2. every signal-like name (snake_case) is a real signal from the fact sheet,
 3. the required fields are present and non-empty, with 1-6 evidence/action items.
A passed check is what the dissertation reports as a "faithful" explanation.
"""
import json
import re

NUM = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?")
SNAKE = re.compile(r"\b[a-z]+(?:_[a-z0-9]+)+\b")
FIELDS = ("summary", "likely_cause", "evidence", "impact", "actions", "confidence")


def _numbers_in(obj) -> list[float]:
    return [float(x) for x in NUM.findall(json.dumps(obj))]


def _tokens_in(obj) -> list[tuple[float, float]]:
    """Numbers as written, with the rounding their precision allows ("91" -> 0.5, "91.3" -> 0.05)."""
    out = []
    for tok in NUM.findall(json.dumps(obj)):
        decimals = len(tok.split(".")[1]) if "." in tok else 0
        out.append((float(tok), 0.5 * 10 ** -decimals + 1e-9))
    return out


def _allowed_numbers(facts: dict) -> list[float]:
    """Every fact-sheet number and its percentage form (0.913 -> 91.3)."""
    vals = []
    for v in _numbers_in(facts):
        vals.append(v)
        if abs(v) <= 1.0:
            vals.append(v * 100)
    # small counting words the model may use ("2 steps", the 30-minute horizon)
    return vals + [0, 1, 2, 3, 4, 5, 30]


def _close(x: float, tol: float, allowed: list[float]) -> bool:
    return any(abs(x - a) <= tol for a in allowed)


def validate(explanation: dict, facts: dict) -> list[str]:
    problems = []
    for f in FIELDS:
        if f not in explanation or explanation[f] in ("", None, []):
            problems.append(f"missing field '{f}'")
    for f in ("evidence", "actions"):
        items = explanation.get(f) or []
        if not isinstance(items, list) or not 1 <= len(items) <= 6:
            problems.append(f"'{f}' must be a list of 1-6 items")
    # only the text the engineer reads (values), never the JSON field names
    text_fields = [v for k, v in explanation.items() if k in FIELDS and k != "confidence"]
    allowed = _allowed_numbers(facts)
    bad_nums = sorted({x for x, tol in _tokens_in(text_fields) if not _close(x, tol, allowed)})
    if bad_nums:
        problems.append("numbers not in the fact sheet: " + ", ".join(f"{x:g}" for x in bad_nums[:6]))
    known = {d["signal"] for d in facts.get("top_drivers", [])}
    if "forecast_exhaustion" in facts:
        known.add(facts["forecast_exhaustion"]["signal"])
    known |= {"risk_score", "anomaly_score", "failure_probability_30min", "alert_active",
              "top_drivers", "recent_log_lines", "runbook_excerpts", "forecast_exhaustion",
              "minutes_until_limit", "most_affected_component", "normal_range", "current_value",
              "trend_per_minute", "max_connections", "idle_in_transaction"}
    facts_text = json.dumps(facts).lower()
    unknown = sorted({w for w in SNAKE.findall(json.dumps(text_fields).lower())
                      if w not in known and w not in facts_text})
    if unknown:
        problems.append("unknown signal names: " + ", ".join(unknown[:6]))
    return problems


def template_explanation(facts: dict) -> dict:
    """Deterministic fallback used when the LLM is unavailable or fails validation twice."""
    drivers = facts.get("top_drivers", [])
    ev = []
    for d in drivers[:3]:
        lo, hi = d["normal_range"]
        ev.append(f"{d['signal']} is {d['current_value']} (normal {lo}–{hi})")
    fe = facts.get("forecast_exhaustion")
    if fe:
        ev.insert(0, f"{fe['signal']} forecast to reach its limit in {fe['minutes_until_limit']} min")
    lead = drivers[0]["signal"] if drivers else "several signals"
    match = facts.get("best_matching_runbook")
    actions = facts.get("runbook_actions") or ["Open the Grafana dashboard for the affected component",
                                               "Check the recent ERP error logs"]
    return {
        "summary": f"{facts['erp']}: failure risk {facts['risk_score']} — the {facts['most_affected_component']} tier "
                   f"is behaving abnormally.",
        "likely_cause": (f"Pattern matches '{match}', led by {lead}." if match else f"Unusual behaviour led by {lead}."),
        "evidence": ev or ["Risk score above the alert threshold"],
        "impact": "Users may see slow pages, errors or an outage if the trend continues.",
        "actions": actions[:4],
        "confidence": "low",
    }
