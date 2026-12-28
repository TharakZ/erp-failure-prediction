"""
ERP-Fail dataset - module M3: fault injection and ground-truth labelling.

Each run:
  1. NORMAL   - business load only, for --normal-min minutes
  2. FAULT    - one fault is injected and ramped up until the ERP fails
                or --max-fault-min passes
  3. RECOVERY - the fault is removed and the ERP is brought back to health

One row per run is appended to the labels file with exact UTC timestamps.
The runner checks for failure itself, so labels never depend on the
prediction system being tested.

FAILURE (the objective definition used in the dissertation), any of:
  a) Odoo's /web/health endpoint fails for 2 consecutive checks (30 s)
  b) the Odoo container restarts or its pod is replaced (OOMKilled, evicted, killed)
  c) user error rate > 5 % for 2 minutes (from Locust live stats)
  d) user p95 response time > 10 s for 2 minutes (from Locust live stats)

Prerequisites (see the plan's installation steps):
  - kind cluster with namespace "erp": Odoo Deployment labelled app=odoo,
    PostgreSQL labelled app=postgres, Service "postgres"
  - Odoo container limits: memory 1536Mi and ephemeral-storage 2Gi (for F1, F5)
  - Chaos Mesh installed (for F1, F2, F6)
  - Normal load running:  locust -f load/locustfile.py --host http://localhost:8069 --autostart
  - pip install "psycopg[binary]" locust

Examples:
  python scenarios/runner.py --runs 24                      # about one day, random faults
  python scenarios/runner.py --runs 4 --faults F3,F4        # only DB faults
  python scenarios/runner.py --runs 6 --faults NONE         # fault-free runs for false-alarm tests
"""
import argparse
import csv
import json
import os
import random
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

NS = os.getenv("ERP_NAMESPACE", "erp")
ODOO_URL = os.getenv("ODOO_URL", "http://localhost:8069")
LOCUST_URL = os.getenv("LOCUST_URL", "http://localhost:8089")
PG = dict(host="localhost", port=int(os.getenv("PG_LOCAL_PORT", "15432")),
          dbname=os.getenv("ODOO_DB", "erp"), user=os.getenv("PG_USER", "odoo"),
          password=os.getenv("PG_PASSWORD", "odoo"))
CHECK_S = 15


# ----------------------------------------------------------------- helpers
def now():
    return datetime.now(timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else ""


def log(msg):
    print(f"[{now():%H:%M:%S}] {msg}", flush=True)


def sh(*args, input_text=None, check=False):
    r = subprocess.run(list(args), input=input_text, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} failed: {r.stderr.strip()}")
    return r


def kubectl(*args, **kw):
    return sh("kubectl", "-n", NS, *args, **kw)


def chaos_apply(kind, name, spec):
    manifest = {"apiVersion": "chaos-mesh.org/v1alpha1", "kind": kind,
                "metadata": {"name": name, "namespace": NS}, "spec": spec}
    kubectl("apply", "-f", "-", input_text=json.dumps(manifest), check=True)


def chaos_delete(kind, name):
    kubectl("delete", kind.lower(), name, "--ignore-not-found", "--wait=true")


def odoo_selector():
    return {"namespaces": [NS], "labelSelectors": {"app": "odoo"}}


def pg_connect():
    import psycopg
    return psycopg.connect(connect_timeout=5, **PG)


# ------------------------------------------------------- failure detection
def health_ok():
    try:
        with urllib.request.urlopen(f"{ODOO_URL}/web/health", timeout=5) as r:
            return r.status == 200
    except Exception:
        return False


def odoo_pod_state():
    """Set of (pod uid, restart count) for Odoo pods; any change means a restart or replacement."""
    r = kubectl("get", "pods", "-l", "app=odoo", "-o", "json")
    if r.returncode != 0:
        return None
    state = set()
    for p in json.loads(r.stdout).get("items", []):
        if p["status"].get("phase") in ("Failed", "Succeeded"):
            continue
        restarts = sum(c.get("restartCount", 0) for c in p["status"].get("containerStatuses", []))
        state.add((p["metadata"]["uid"], restarts))
    return state


def locust_stats():
    """Current error ratio and p95 (ms) from Locust's live stats, or (None, None)."""
    try:
        with urllib.request.urlopen(f"{LOCUST_URL}/stats/requests", timeout=5) as r:
            s = json.load(r)
        rps = s.get("total_rps") or 0
        fail = s.get("total_fail_per_sec") or 0
        p95 = (s.get("current_response_time_percentiles") or {}).get("response_time_percentile_0.95")
        return (fail / rps if rps > 0 else 0.0), p95
    except Exception:
        return None, None


class FailureDetector:
    def __init__(self):
        self.baseline = odoo_pod_state()
        self.bad_health = self.bad_err = self.bad_p95 = 0

    def check(self):
        """Return a failure reason string, or None while the ERP is still healthy."""
        state = odoo_pod_state()
        if self.baseline is not None and state is not None and state != self.baseline:
            return "pod_restart_or_replaced"
        self.bad_health = self.bad_health + 1 if not health_ok() else 0
        if self.bad_health >= 2:
            return "health_check_failed"
        err, p95 = locust_stats()
        self.bad_err = self.bad_err + 1 if (err is not None and err > 0.05) else 0
        self.bad_p95 = self.bad_p95 + 1 if (p95 is not None and p95 > 10_000) else 0
        needed = 120 // CHECK_S
        if self.bad_err >= needed:
            return "error_rate_over_5pct"
        if self.bad_p95 >= needed:
            return "p95_over_10s"
        return None


# ------------------------------------------------------------------ faults
class Fault:
    """Base class. start() injects, step() ramps it up every CHECK_S seconds, stop() removes it."""
    code = "NONE"
    sudden = False  # True for faults with no warning signs (analysed separately)

    def __init__(self, rng):
        self.rng = rng
        self.params = {}

    def start(self):
        pass

    def step(self, elapsed_s):
        pass

    def stop(self):
        pass


class MemoryLeak(Fault):
    """F1: memory grows inside the Odoo container until it is OOMKilled."""
    code = "F1"

    def start(self):
        self.params = {"size_mb": self.rng.choice([1300, 1500, 1700]),
                       "ramp_min": self.rng.randint(8, 20)}
        # 'time' grows memory gradually; oomScoreAdj makes the kernel kill Odoo, not the stressor.
        # If your Chaos Mesh version rejects either field, remove it and see the README.
        chaos_apply("StressChaos", "erpfail-f1", {
            "mode": "one", "selector": odoo_selector(), "containerNames": ["odoo"],
            "stressors": {"memory": {"workers": 1, "size": f"{self.params['size_mb']}MB",
                                     "time": f"{self.params['ramp_min']}m", "oomScoreAdj": -1000}},
            "duration": "60m"})

    def stop(self):
        chaos_delete("StressChaos", "erpfail-f1")


class CpuSaturation(Fault):
    """F2: CPU load in the Odoo container, rising every 3 minutes."""
    code = "F2"

    def start(self):
        self.params = {"workers": self.rng.randint(2, 4), "start_load": self.rng.choice([40, 50, 60])}
        self.level = None
        self.step(0)

    def step(self, elapsed_s):
        load = min(100, self.params["start_load"] + 10 * int(elapsed_s // 180))
        if load != self.level:
            self.level = load
            chaos_delete("StressChaos", "erpfail-f2")
            chaos_apply("StressChaos", "erpfail-f2", {
                "mode": "one", "selector": odoo_selector(), "containerNames": ["odoo"],
                "stressors": {"cpu": {"workers": self.params["workers"], "load": load}},
                "duration": "60m"})

    def stop(self):
        chaos_delete("StressChaos", "erpfail-f2")


class ConnectionExhaustion(Fault):
    """F3: idle database connections pile up towards max_connections."""
    code = "F3"

    def start(self):
        self.params = {"per_step": self.rng.randint(2, 5), "limit": 110}
        self.conns = []

    def step(self, elapsed_s):
        for _ in range(self.params["per_step"]):
            if len(self.conns) >= self.params["limit"]:
                return
            try:
                self.conns.append(pg_connect())
            except Exception:
                return  # the database refuses new connections: Odoo will start failing too

    def stop(self):
        for c in self.conns:
            try:
                c.close()
            except Exception:
                pass
        self.conns = []


class LockContention(Fault):
    """F4: a 'stuck' transaction holds a table lock for longer and longer."""
    code = "F4"

    def start(self):
        self.params = {"table": self.rng.choice(["sale_order", "stock_move", "account_move"]),
                       "growth_s_per_min": self.rng.choice([2, 3, 4])}
        self.stop_flag = threading.Event()
        self.t0 = time.time()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while not self.stop_flag.is_set():
            minutes = (time.time() - self.t0) / 60
            hold = min(55, 10 + self.params["growth_s_per_min"] * minutes)
            try:
                with pg_connect() as conn:
                    conn.execute(f"LOCK TABLE {self.params['table']} IN SHARE ROW EXCLUSIVE MODE")
                    self.stop_flag.wait(hold)
                    conn.rollback()
            except Exception as e:
                log(f"F4 lock attempt failed: {e}")
            self.stop_flag.wait(max(5, 60 - hold))

    def stop(self):
        self.stop_flag.set()
        self.thread.join(timeout=70)


class DiskFill(Fault):
    """F5: the Odoo container's disk fills until Kubernetes evicts the pod (ephemeral-storage limit)."""
    code = "F5"

    def start(self):
        self.params = {"mb_per_step": self.rng.choice([20, 30, 45, 60])}

    def step(self, elapsed_s):
        n = self.params["mb_per_step"]
        kubectl("exec", "deploy/odoo", "-c", "odoo", "--", "sh", "-c",
                f"dd if=/dev/urandom of=/tmp/erpfail_$(date +%s) bs=1M count={n} status=none")

    def stop(self):
        kubectl("exec", "deploy/odoo", "-c", "odoo", "--", "sh", "-c", "rm -f /tmp/erpfail_*")


class DbLatency(Fault):
    """F6: network delay between Odoo and PostgreSQL, rising every 3 minutes."""
    code = "F6"

    def start(self):
        self.params = {"start_ms": self.rng.choice([10, 20, 30]),
                       "add_ms_per_3min": self.rng.choice([20, 35, 50])}
        self.level = None
        self.step(0)

    def step(self, elapsed_s):
        ms = self.params["start_ms"] + self.params["add_ms_per_3min"] * int(elapsed_s // 180)
        if ms != self.level:
            self.level = ms
            chaos_delete("NetworkChaos", "erpfail-f6")
            chaos_apply("NetworkChaos", "erpfail-f6", {
                "action": "delay", "mode": "all", "selector": odoo_selector(), "direction": "to",
                "target": {"mode": "all", "selector": {"namespaces": [NS],
                                                       "labelSelectors": {"app": "postgres"}}},
                "delay": {"latency": f"{ms}ms", "jitter": f"{max(1, ms // 5)}ms", "correlation": "25"},
                "duration": "60m"})

    def stop(self):
        chaos_delete("NetworkChaos", "erpfail-f6")


class PodKill(Fault):
    """F7: the Odoo pod is killed with no warning. A control case: it should NOT be predictable."""
    code = "F7"
    sudden = True

    def start(self):
        self.params = {"delay_s": self.rng.randint(60, 600)}
        self.killed = False

    def step(self, elapsed_s):
        if not self.killed and elapsed_s >= self.params["delay_s"]:
            kubectl("delete", "pod", "-l", "app=odoo", "--wait=false")
            self.killed = True


class BatchOverload(Fault):
    """F8: heavy month-end reports on top of normal load."""
    code = "F8"

    def start(self):
        self.params = {"users": self.rng.randint(10, 30), "spawn_rate": 0.05}
        here = Path(__file__).resolve().parent.parent
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "locust", "-f", str(here / "load" / "batchfile.py"),
             "--host", ODOO_URL, "--headless", "-u", str(self.params["users"]),
             "-r", str(self.params["spawn_rate"]), "--web-port", "8090", "--only-summary"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()


FAULTS = {f.code: f for f in
          (Fault, MemoryLeak, CpuSaturation, ConnectionExhaustion, LockContention,
           DiskFill, DbLatency, PodKill, BatchOverload)}


# ---------------------------------------------------------------- recovery
def recover(max_wait_s=300):
    """Wait for Odoo to be healthy again; restart it if it doesn't come back on its own."""
    kubectl("delete", "pod", "--field-selector=status.phase==Failed", "--ignore-not-found")
    deadline = time.time() + max_wait_s
    while time.time() < deadline:
        if health_ok():
            return True
        time.sleep(CHECK_S)
    log("Odoo still unhealthy, restarting the deployment")
    kubectl("rollout", "restart", "deploy/odoo")
    kubectl("rollout", "status", "deploy/odoo", "--timeout=600s")
    return health_ok()


# --------------------------------------------------------------------- run
FIELDS = ["run_id", "fault", "sudden", "params", "run_start", "fault_start",
          "failure_start", "failure_reason", "fault_end", "run_end"]


def run_once(code, args, rng, writer, fh):
    run_start = now()
    run_id = f"{run_start:%Y%m%dT%H%M%S}_{code}"
    fault = FAULTS[code](rng)
    log(f"=== {run_id}: normal load for {args.normal_min} min")
    time.sleep(args.normal_min * 60)

    fault_start, failure_start, reason = now(), None, ""
    if code != "NONE":
        log(f"{run_id}: injecting {code}")
        detector = FailureDetector()
        fault.start()
        log(f"{run_id}: params {fault.params}")
        try:
            while (elapsed := (now() - fault_start).total_seconds()) < args.max_fault_min * 60:
                fault.step(elapsed)
                time.sleep(CHECK_S)
                reason = detector.check()
                if reason:
                    failure_start = now()
                    log(f"{run_id}: FAILURE ({reason}) after {elapsed / 60:.1f} min")
                    time.sleep(120)  # keep 2 min of the failure period in the data
                    break
        finally:
            fault.stop()
    fault_end = now()

    log(f"{run_id}: recovering")
    recover()
    time.sleep(args.recovery_min * 60)
    row = {"run_id": run_id, "fault": code, "sudden": int(fault.sudden),
           "params": json.dumps(fault.params), "run_start": iso(run_start),
           "fault_start": iso(fault_start) if code != "NONE" else "",
           "failure_start": iso(failure_start), "failure_reason": reason or "",
           "fault_end": iso(fault_end) if code != "NONE" else "", "run_end": iso(now())}
    writer.writerow(row)
    fh.flush()
    log(f"{run_id}: done ({'failed' if failure_start else 'no failure'})")


def main():
    ap = argparse.ArgumentParser(description="Inject ERP faults and record ground-truth labels.")
    ap.add_argument("--runs", type=int, default=8)
    ap.add_argument("--faults", default="F1,F2,F3,F4,F5,F6,F7,F8",
                    help="comma list of F1..F8, or NONE for fault-free runs")
    ap.add_argument("--normal-min", type=float, default=30)
    ap.add_argument("--max-fault-min", type=float, default=25)
    ap.add_argument("--recovery-min", type=float, default=8)
    ap.add_argument("--out", default="data/labels.csv")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args()

    codes = [c.strip().upper() for c in args.faults.split(",") if c.strip()]
    unknown = [c for c in codes if c not in FAULTS]
    if unknown:
        sys.exit(f"Unknown fault code(s): {unknown}")
    rng = random.Random(args.seed)
    plan = []
    while len(plan) < args.runs:  # balanced: every fault once before any repeats
        batch = codes[:]
        rng.shuffle(batch)
        plan += batch
    plan = plan[:args.runs]
    log(f"Plan: {plan}")

    if not health_ok():
        sys.exit(f"Odoo is not healthy at {ODOO_URL}; start the stack first.")
    if locust_stats() == (None, None):
        log(f"WARNING: no Locust stats at {LOCUST_URL}; rules (c) and (d) are disabled.")

    # PostgreSQL is reachable on localhost:15432 through the kind NodePort (deploy/kind.yaml).
    # Fall back to a port-forward only if that port is closed.
    pf = None
    try:
        pg_connect().close()
    except Exception:
        pf = subprocess.Popen(["kubectl", "-n", NS, "port-forward", "svc/postgres",
                               f"{PG['port']}:5432"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
        time.sleep(3)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    new_file = not out.exists()
    try:
        with out.open("a", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=FIELDS)
            if new_file:
                writer.writeheader()
            for code in plan:
                try:
                    run_once(code, args, rng, writer, fh)
                except Exception as e:  # one broken run must not stop the night
                    log(f"Run with {code} crashed: {e}; recovering and moving on")
                    recover()
    finally:
        if pf:
            pf.terminate()


if __name__ == "__main__":
    main()
