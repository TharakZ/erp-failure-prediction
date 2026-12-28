# Month-end batch overload

## Symptoms
app_cpu_cores high, app_p95_seconds and db_locks rising during reporting or month-end closing; many large exports.

## Likely causes
Many heavy reports, exports and closing jobs at the same time as normal users.

## Actions
1. Identify the heavy reports and exports in the access log.
2. Queue or schedule large exports and closing jobs instead of running them interactively.
3. Temporarily add workers or CPU for the closing period.
4. Ask finance users to stagger heavy reports.
