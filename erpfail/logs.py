"""Groups raw ERP log lines into templates with Drain3 (He et al., 2017).

Feature produced: log_templates = number of distinct error/warning templates seen in a minute.
A sudden rise means new kinds of errors are appearing, which often comes before a failure.
The miner's state is saved so live prediction uses the same templates as training.
"""
import re
from pathlib import Path

import pandas as pd

# Odoo log line: "2026-12-22 10:00:01,123 42 ERROR erp odoo.sql_db: bad query ..."
ODOO_PREFIX = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ \d+ (\w+) \S+ (\S+): (.*)$")


def normalise(line: str) -> str:
    """Strip the timestamp/pid/db prefix so only logger + message are mined."""
    m = ODOO_PREFIX.match(line.strip())
    if m:
        return f"{m.group(1)} {m.group(2)}: {m.group(3)}"[:500]
    return line.strip()[:500]


class TemplateCounter:
    def __init__(self, state_file: str | Path | None = None):
        from drain3 import TemplateMiner
        from drain3.template_miner_config import TemplateMinerConfig

        cfg = TemplateMinerConfig()
        cfg.profiling_enabled = False
        cfg.drain_sim_th = 0.5
        cfg.drain_depth = 4
        cfg.mask_prefix, cfg.mask_suffix = "<", ">"
        from drain3.masking import MaskingInstruction
        cfg.masking_instructions = [
            MaskingInstruction(r"\b\d+(\.\d+)?\b", "NUM"),
            MaskingInstruction(r"\b[0-9a-f]{8,}\b", "HEX"),
            MaskingInstruction(r"'[^']*'", "STR"),
        ]
        persistence = None
        if state_file:
            from drain3.file_persistence import FilePersistence
            Path(state_file).parent.mkdir(parents=True, exist_ok=True)
            persistence = FilePersistence(str(state_file))
        self.miner = TemplateMiner(persistence, cfg)

    def template_id(self, line: str) -> int:
        return self.miner.add_log_message(normalise(line))["cluster_id"]

    def per_minute(self, lines: list[tuple[pd.Timestamp, str]]) -> pd.Series:
        """Distinct templates per minute for (timestamp, line) pairs."""
        if not lines:
            return pd.Series(dtype="float64", name="log_templates")
        rows = [(ts.floor("min"), self.template_id(text)) for ts, text in sorted(lines)]
        df = pd.DataFrame(rows, columns=["minute", "tid"])
        return df.groupby("minute")["tid"].nunique().astype(float).rename("log_templates")

    @property
    def n_templates(self) -> int:
        return len(self.miner.drain.clusters)
