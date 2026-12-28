# Sudden pod termination

## Symptoms
Health probe fails and app_restarts increases with no warning signs before.

## Likely causes
Node problems, manual deletion, kernel OOM of another process, or a crash in native code. Sudden failures usually cannot be predicted from trends.

## Actions
1. Check pod events: kubectl -n erp describe pod -l app=odoo.
2. Check node events and kernel logs for OOM or hardware errors.
3. Make sure at least two replicas run in production so one crash does not cause an outage.
