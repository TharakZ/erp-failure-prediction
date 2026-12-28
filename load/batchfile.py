"""
ERP-Fail dataset - fault F8: heavy "month-end" batch load.

Started by the scenario runner on top of the normal load. These users pull
large order and stock lists back to back, as finance does at month-end.

Kept in a separate file on purpose: the business-day shape in locustfile.py
must not apply here, so we import the module (not the classes) to stop Locust
from also spawning the normal users.

Manual run:
    locust -f load/batchfile.py --host http://localhost:8069 --headless -u 20 -r 1
"""
from locust import between, task

import locustfile as base


class BatchUser(base.OdooUser):
    wait_time = between(0.5, 2)

    @task(3)
    def big_order_export(self):
        self.call("sale.order.line", "search_read", [[]],
                  {"fields": ["order_id", "product_id", "product_uom_qty", "price_subtotal"],
                   "limit": 5000})

    @task(2)
    def full_stock_listing(self):
        self.call("stock.move", "search_read", [[]],
                  {"fields": ["product_id", "product_uom_qty", "state", "date"], "limit": 5000})

    @task(1)
    def invoice_listing(self):
        self.call("account.move.line", "search_read", [[]],
                  {"fields": ["move_id", "account_id", "debit", "credit"], "limit": 5000})
