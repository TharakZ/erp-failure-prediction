# Slow database / network latency

## Symptoms
app_p95_seconds and app_probe_seconds rising while CPU and memory look normal; slow-request warnings; timeouts.

## Likely causes
Network latency between the application and the database, an overloaded database host, or storage I/O problems.

## Actions
1. Compare query time and total time in the Odoo access log to see if the database or the network is slow.
2. Check node and network health between the Odoo and PostgreSQL pods.
3. Check database host I/O and CPU; look for vacuum or backup jobs.
4. Fail over or move the workload if the network path is degraded.
