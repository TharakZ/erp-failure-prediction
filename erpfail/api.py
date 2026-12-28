"""REST API + dashboard.

    MODE=replay uvicorn erpfail.api:app --port 8000      # demo on recorded test runs
    MODE=live   uvicorn erpfail.api:app --port 8000      # real-time on the running ERP

Endpoints: /api/status /api/timeline /api/signals /api/incidents /api/incidents/{id}
           /api/explain (POST) /api/model /metrics (Prometheus) and the dashboard at /
"""
import json
from contextlib import asynccontextmanager

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import ARTIFACTS, ROOT, __version__
from .service import PredictionService, iso

service: PredictionService | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global service
    service = PredictionService()
    service.start()
    yield
    service.stop()


app = FastAPI(title="ERP Failure Prediction", version=__version__, lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.get("/api/status")
def status():
    latest = service.store.latest_prediction()
    incidents = service.store.incidents(1)
    open_inc = incidents[0] if incidents and not incidents[0]["end"] and latest and latest["alert"] else None
    src = service.source
    return {
        "mode": service.mode, "erp": service.profile.display_name, "version": __version__,
        "synthetic": getattr(src, "synthetic", False),
        "progress": {"done": getattr(src, "done", None), "total": getattr(src, "total", None)},
        "service": service.status, "llm": {"enabled": service.explainer.llm_ok, "model": service.explainer.client.model},
        "threshold": service.predictor.fusion.threshold, "latest": latest, "open_incident": open_inc,
    }


@app.get("/api/timeline")
def timeline(points: int = Query(240, ge=10, le=20000)):
    """The last `points` minutes processed (replayed runs are not continuous in time)."""
    preds = service.store.predictions_last(points)
    since = preds[0]["t"] if preds else iso(pd.Timestamp.now(tz="UTC"))
    return {"threshold": service.predictor.fusion.threshold,
            "points": [{k: p[k] for k in ("t", "risk", "p_failure", "anomaly", "tte_min", "alert", "run_id")} for p in preds],
            "events": service.store.events(since)}


@app.get("/api/signals")
def signals(points: int = Query(120, ge=10, le=20000), names: str | None = None):
    rows = service.store.signals_last(points)
    wanted = names.split(",") if names else list(service.predictor.capacity) + ["app_p95_seconds", "app_cpu_cores", "db_locks"]
    stats = service.predictor.normal_stats
    return {"series": {n: {"unit": service.profile.unit_of(n), "normal": stats.get(n),
                           "points": [{"t": r["t"], "v": r.get(n)} for r in rows]} for n in wanted},
            "forecasts": service.forecast_paths()}


@app.get("/api/incidents")
def incidents(limit: int = 50):
    return service.store.incidents(limit)


@app.get("/api/incidents/{iid}")
def incident(iid: int):
    inc = service.store.incident(iid)
    if not inc:
        raise HTTPException(404, "incident not found")
    return inc


@app.post("/api/explain")
def explain_now():
    res = service.explain_now()
    if res is None:
        raise HTTPException(409, "no prediction yet")
    return res


@app.get("/api/model")
def model():
    info = dict(service.predictor.info)
    results = ARTIFACTS.parent / "evaluation" / "results" / "results.json"
    if results.exists():
        info["evaluation"] = json.loads(results.read_text())
    return info


@app.get("/metrics", response_class=PlainTextResponse)
def metrics():
    p = service.store.latest_prediction()
    if not p:
        return "# no prediction yet\n"
    lines = ["# HELP erp_failure_risk Fused failure risk (0-1).", "# TYPE erp_failure_risk gauge",
             f'erp_failure_risk{{component="overall"}} {p["risk"]}']
    lines += [f'erp_failure_risk{{component="{c}"}} {v}' for c, v in p["components"].items()]
    lines += ["# TYPE erp_failure_probability gauge", f"erp_failure_probability {p['p_failure']}",
              "# TYPE erp_anomaly_score gauge", f"erp_anomaly_score {p['anomaly']}",
              "# TYPE erp_minutes_to_exhaustion gauge",
              f'erp_minutes_to_exhaustion{{signal="{p["tte_signal"]}"}} {p["tte_min"]}',
              "# TYPE erp_alert_active gauge", f"erp_alert_active {int(p['alert'])}"]
    return "\n".join(lines) + "\n"


@app.get("/")
def root():
    return RedirectResponse("/dashboard/")


app.mount("/dashboard", StaticFiles(directory=ROOT / "dashboard", html=True), name="dashboard")
