"""Loads the ERP connector profile (config/profiles/*.yaml)."""
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import ROOT

DEFAULT_PROFILE = ROOT / "config" / "profiles" / "odoo.yaml"


@dataclass
class Signal:
    name: str
    source: str
    query: str
    component: str
    unit: str = ""
    fill: float | None = None


@dataclass
class Profile:
    erp: str
    display_name: str
    prometheus_url: str
    loki_url: str
    signals: dict[str, Signal]
    capacity: dict[str, dict]
    baseline_rules: list[dict]
    log_lines: dict | None = None
    runbooks: Path | None = None
    path: Path | None = None
    extra: dict = field(default_factory=dict)

    @property
    def signal_names(self) -> list[str]:
        return list(self.signals)

    def component_of(self, signal: str) -> str:
        if signal == "log_templates":
            return (self.log_lines or {}).get("component", "application")
        s = self.signals.get(signal)
        return s.component if s else "application"

    def unit_of(self, signal: str) -> str:
        if signal == "log_templates":
            return "distinct error/warning templates per minute"
        s = self.signals.get(signal)
        return s.unit if s else ""


def load_profile(path: str | os.PathLike | None = None) -> Profile:
    path = Path(path or os.getenv("ERP_PROFILE") or DEFAULT_PROFILE)
    if not path.is_absolute() and not path.exists():
        path = ROOT / path
    raw = yaml.safe_load(path.read_text())
    signals = {
        name: Signal(name=name, source=spec["source"], query=" ".join(spec["query"].split()),
                     component=spec.get("component", "application"), unit=spec.get("unit", ""),
                     fill=spec.get("fill"))
        for name, spec in raw["signals"].items()
    }
    runbooks = raw.get("runbooks")
    return Profile(
        erp=raw["erp"], display_name=raw.get("display_name", raw["erp"]),
        prometheus_url=os.getenv("PROMETHEUS_URL", raw.get("prometheus_url", "http://localhost:9090")),
        loki_url=os.getenv("LOKI_URL", raw.get("loki_url", "http://localhost:3100")),
        signals=signals, capacity=raw.get("capacity", {}), baseline_rules=raw.get("baseline_rules", []),
        log_lines=raw.get("log_lines"), runbooks=(ROOT / runbooks) if runbooks else None, path=path,
    )
