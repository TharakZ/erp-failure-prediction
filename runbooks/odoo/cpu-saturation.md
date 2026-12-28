# Odoo CPU saturation

## Symptoms
app_cpu_cores near the CPU limit; app_p95_seconds rising; 'CPU time limit' warnings; timeouts.

## Likely causes
Too few workers for the load, an expensive computation or report, or a busy scheduled action competing with users.

## Actions
1. Check which endpoints are slow in the access log and which scheduled actions are running.
2. Postpone heavy scheduled actions and reports to off-peak hours.
3. Increase the CPU limit or the number of workers if the node has capacity.
4. Profile the slow model methods (Odoo profiler) for later optimisation.
