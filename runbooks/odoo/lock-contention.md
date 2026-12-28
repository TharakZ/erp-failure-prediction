# Database lock contention

## Symptoms
db_longest_tx_seconds and db_locks rising; db_idle_in_tx above zero; 'could not obtain lock', 'deadlock detected' or 'could not serialize' errors; slow confirmations.

## Likely causes
A long-running or abandoned transaction holding locks on busy tables such as sale_order, stock_move or account_move; concurrent batch jobs.

## Actions
1. Find the blocking session: SELECT pid, now()-xact_start, state, query FROM pg_stat_activity ORDER BY xact_start;
2. Cancel or terminate the blocking transaction if it is abandoned (pg_cancel_backend / pg_terminate_backend).
3. Set idle_in_transaction_session_timeout to stop abandoned transactions holding locks.
4. Reschedule batch jobs that update the same tables as users.
