# Database connection exhaustion

## Symptoms
db_conn_ratio approaching 1.0 (max_connections); 'too many clients already' errors; login failures.

## Likely causes
Connection leak in a script or integration, idle connections piling up, or db_maxconn × workers exceeding PostgreSQL max_connections.

## Actions
1. List connections by client and state: SELECT client_addr, state, count(*) FROM pg_stat_activity GROUP BY 1,2;
2. Terminate idle connections from the leaking client (pg_terminate_backend) after confirming they are not needed.
3. Make sure workers × db_maxconn stays below max_connections; add PgBouncer if needed.
4. Fix the integration or script that does not close its connections.
