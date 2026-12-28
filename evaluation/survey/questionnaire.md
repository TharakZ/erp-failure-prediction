# ERP alert explanation questionnaire

Thank you for taking part. For each incident you see two messages about the same ERP problem: a **plain alert** (what a threshold monitoring tool sends) and an **AI explanation**. Rate each message from 1 (strongly disagree) to 5 (strongly agree). About 15 minutes. Answers are anonymous; only your job role and years of experience are recorded.

Statements to rate for each message:

- **Clarity:** I understand what is going wrong.
- **Correctness:** The message seems technically correct for the evidence shown.
- **Actionability:** I know what to do next.


## Incident 1

**Plain alert:** ALERT: node_mem_used_ratio = 0.409 (above normal threshold 0.391)

**AI explanation:** Odoo 19 Community ERP system is at high risk of failure due to rising memory usage and recent errors.  
*Likely cause:* Odoo worker memory exhaustion  
*Impact:* High  
*Evidence:* node_mem_used_ratio: 0.409 (outside normal range [0.373, 0.391]); app_mem_ratio: 0.409 (rising steadily towards 1.0); 2026-12-27 17:21:16,450 18 ERROR erp odoo.http: Exception during request handling. 
; 2026-12-27 17:23:42,554 18 ERROR erp odoo.http: Exception during request handling. 
  
*Recommended actions:* (1) Identify the request or scheduled action running when memory grew (Odoo logs, werkzeug lines). (2) Lower limit_memory_soft so workers recycle earlier, or raise the container memory limit if the growth is legitimate load. (3) Restart the Odoo deployment during a quiet period to release memory if the limit is minutes away. (4) Investigate custom modules and large exports; paginate big reads.

| | Clarity (1-5) | Correctness (1-5) | Actionability (1-5) |
| --- | --- | --- | --- |
| Plain alert | | | |
| AI explanation | | | |

## Incident 2

**Plain alert:** ALERT: db_longest_tx_seconds = 0.216 (above normal threshold 0.0949)

**AI explanation:** Odoo 19 Community ERP is at risk of failure due to high anomaly scores and increasing database transaction times.  
*Likely cause:* Database lock contention  
*Impact:* High  
*Evidence:* db_longest_tx_seconds = 0.216 (normal range: 0.0, 0.095); db_longest_tx_seconds trend per minute: 0.0176; recent log lines: 'could not obtain lock', 'deadlock detected' or 'could not serialize' errors  
*Recommended actions:* (1) Find the blocking session: SELECT pid, now()-xact_start, state, query FROM pg_stat_activity ORDER BY xact_start; (2) Cancel or terminate the blocking transaction if it is abandoned (pg_cancel_backend / pg_terminate_backend). (3) Set idle_in_transaction_session_timeout to stop abandoned transactions holding locks.

| | Clarity (1-5) | Correctness (1-5) | Actionability (1-5) |
| --- | --- | --- | --- |
| Plain alert | | | |
| AI explanation | | | |

## Incident 3

**Plain alert:** ALERT: node_mem_used_ratio = 0.363 (above normal threshold 0.391)

**AI explanation:** Odoo 19 Community ERP system is at risk of failure due to high memory usage and potential CPU saturation.  
*Likely cause:* node_mem_used_ratio exceeding normal range  
*Impact:* memory exhaustion and potential CPU saturation may lead to system failure  
*Evidence:* node_mem_used_ratio: 0.363 (outside normal range [0.373, 0.391]); trend_per_minute: -0.002 (memory usage decreasing); app_mem_ratio rising steadily towards 1.0  
*Recommended actions:* (1) Identify the request or scheduled action running when memory grew (Odoo logs, werkzeug lines). (2) Lower limit_memory_soft so workers recycle earlier, or raise the container memory limit if the growth is legitimate load. (3) Restart the Odoo deployment during a quiet period to release memory if the limit is minutes away. (4) Investigate custom modules and large exports; paginate big reads.

| | Clarity (1-5) | Correctness (1-5) | Actionability (1-5) |
| --- | --- | --- | --- |
| Plain alert | | | |
| AI explanation | | | |

## Incident 4

**Plain alert:** ALERT: db_longest_tx_seconds = 0 (above normal threshold 0.0949)

**AI explanation:** Odoo 19 Community ERP system is at high risk of failure due to high anomaly score and risk score, with a predicted failure probability of 13% in 30 minutes.  
*Likely cause:* Database lock contention  
*Impact:* High  
*Evidence:* db_longest_tx_seconds: 0.0 (normal range: 0.0-0.095); db_locks rising; db_idle_in_tx above zero; could not obtain lock, deadlock detected, or could not serialize errors  
*Recommended actions:* (1) Find the blocking session: SELECT pid, now()-xact_start, state, query FROM pg_stat_activity ORDER BY xact_start; (2) Cancel or terminate the blocking transaction if it is abandoned (pg_cancel_backend / pg_terminate_backend). (3) Set idle_in_transaction_session_timeout to stop abandoned transactions holding locks. (4) Reschedule batch jobs that update the same tables as users.

| | Clarity (1-5) | Correctness (1-5) | Actionability (1-5) |
| --- | --- | --- | --- |
| Plain alert | | | |
| AI explanation | | | |

## About you

- Job role:
- Years of experience with ERP or IT operations:
- Any comments on the explanations:
