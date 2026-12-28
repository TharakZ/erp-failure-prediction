"""
ERP-Fail dataset - module M1: simulated business load for Odoo 19.

Simulated users log in and work through realistic ERP actions over Odoo's
JSON-RPC web API: browsing products, creating and confirming sales orders,
checking stock, listing invoices and pulling large order lists.

The number of users follows a compressed "business day" curve (quiet start,
morning peak, lunch dip, afternoon peak) with random noise, and every 5th
cycle is a "month-end" spike. The cycle length (default 120 min) is
deliberately different from the 90-minute experiment runs, so faults land at
different load levels.

Run (from the repo root, Locust web UI kept on so the runner can read live stats):
    locust -f load/locustfile.py --host http://localhost:8069 --autostart

Environment variables:
    ODOO_DB=erp  ODOO_USER=admin  ODOO_PASSWORD=admin
    LOAD_PEAK_USERS=25     peak concurrent users
    LOAD_CYCLE_MIN=120     length of one compressed business day, minutes
"""
import math
import os
import random

from locust import HttpUser, LoadTestShape, between, task

DB = os.getenv("ODOO_DB", "erp")
LOGIN = os.getenv("ODOO_USER", "admin")
PASSWORD = os.getenv("ODOO_PASSWORD", "admin")
PEAK = int(os.getenv("LOAD_PEAK_USERS", "25"))
CYCLE_S = int(os.getenv("LOAD_CYCLE_MIN", "120")) * 60


class OdooUser(HttpUser):
    """A typical ERP user: sales, stock and invoicing actions."""

    wait_time = between(2, 8)

    # ---------- session and RPC helpers ----------
    def on_start(self):
        self._rid = 0
        self.need_login = False
        self.partner_ids, self.product_ids = [], []
        self.login()

    def login(self):
        self.need_login = False
        self._rpc("/web/session/authenticate",
                  {"db": DB, "login": LOGIN, "password": PASSWORD}, name="login")
        self.partner_ids = self.call("res.partner", "search",
                                     [[["customer_rank", ">", 0]]], {"limit": 50}) or []
        self.product_ids = self.call("product.product", "search",
                                     [[["sale_ok", "=", True]]], {"limit": 100}) or []

    def _rpc(self, url, params, name):
        self._rid += 1
        payload = {"jsonrpc": "2.0", "method": "call", "params": params, "id": self._rid}
        with self.client.post(url, json=payload, name=name, catch_response=True) as resp:
            try:
                body = resp.json()
            except ValueError:
                resp.failure(f"HTTP {resp.status_code}, non-JSON body")
                return None
            if isinstance(body, dict) and body.get("error"):
                err = body["error"]
                msg = (err.get("data") or {}).get("message") or err.get("message", "error")
                if err.get("code") == 100:  # Odoo: session expired (e.g. after a pod restart)
                    self.need_login = True
                resp.failure(str(msg)[:200])
                return None
            resp.success()
            return body.get("result") if isinstance(body, dict) else None

    def call(self, model, method, args, kwargs=None):
        if self.need_login:
            self.login()
        return self._rpc("/web/dataset/call_kw",
                         {"model": model, "method": method, "args": args, "kwargs": kwargs or {}},
                         name=f"{model}.{method}")

    # ---------- ERP user journeys (weights = how often) ----------
    @task(5)
    def browse_products(self):
        self.call("product.product", "search_read", [[["sale_ok", "=", True]]],
                  {"fields": ["name", "list_price", "qty_available"], "limit": 80})

    @task(3)
    def create_and_confirm_order(self):
        if not self.partner_ids or not self.product_ids:
            return
        lines = [[0, 0, {"product_id": random.choice(self.product_ids),
                         "product_uom_qty": random.randint(1, 5)}]
                 for _ in range(random.randint(1, 6))]
        order_id = self.call("sale.order", "create",
                             [{"partner_id": random.choice(self.partner_ids), "order_line": lines}])
        if isinstance(order_id, list):
            order_id = order_id[0] if order_id else None
        if order_id and random.random() < 0.7:
            self.call("sale.order", "action_confirm", [[order_id]])

    @task(2)
    def check_stock(self):
        self.call("stock.quant", "search_read", [[["location_id.usage", "=", "internal"]]],
                  {"fields": ["product_id", "quantity"], "limit": 200})

    @task(2)
    def list_invoices(self):
        self.call("account.move", "search_read", [[["move_type", "=", "out_invoice"]]],
                  {"fields": ["name", "amount_total", "state"], "limit": 50})

    @task(1)
    def order_report(self):
        self.call("sale.order", "search_read", [[["state", "in", ["sale", "done"]]]],
                  {"fields": ["name", "amount_total", "partner_id", "date_order"],
                   "limit": 500, "order": "date_order desc"})


class BusinessDayShape(LoadTestShape):
    """Users over time: a compressed working day that repeats every CYCLE_S seconds."""

    def tick(self):
        t = self.get_run_time()
        cycle = int(t // CYCLE_S)
        phase = (t % CYCLE_S) / CYCLE_S                       # 0 .. 1 through the "day"
        level = 0.15 + 0.85 * max(0.0, math.sin(math.pi * phase))
        level -= 0.35 * math.exp(-((phase - 0.5) ** 2) / 0.003)  # lunch dip
        if cycle % 5 == 4:                                     # month-end spike
            level *= 1.4
        noise = random.Random(int(t // 60)).uniform(0.85, 1.15)  # same noise for a whole minute
        users = max(1, round(PEAK * max(0.1, level) * noise))
        return users, max(1, users)
