# Odoo worker memory exhaustion

## Symptoms
app_mem_ratio rising steadily towards 1.0; log lines 'virtual memory limit reached'; app_restarts increasing; OOMKilled pods.

## Likely causes
A memory leak in a custom module or a large report/export loading many records into memory; too few workers recycled; memory limit set too low for the workload.

## Actions
1. Identify the request or scheduled action running when memory grew (Odoo logs, werkzeug lines).
2. Lower limit_memory_soft so workers recycle earlier, or raise the container memory limit if the growth is legitimate load.
3. Restart the Odoo deployment during a quiet period to release memory if the limit is minutes away.
4. Investigate custom modules and large exports; paginate big reads.
