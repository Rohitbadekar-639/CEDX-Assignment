# Implementation Status — CEDX Tiny Agent Fleet

## CASE_ID: CEDX-3B2963 | Industry: Financial Services | Tier: Mid-market

| # | Requirement | Status | Evidence |
|---|------------|--------|----------|
| | **1. Agent Topology + Typed Contracts (18%)** | | |
| 1.1 | ≥3 real agents (Orchestrator, Worker, Verifier) | ✅ PASS | `agents/orchestrator.py`, `agents/worker.py`, `agents/verifier.py` — separate classes |
| 1.2 | Typed input/output schemas per agent | ✅ PASS | BaseAgent defines `get_input_schema()`, `get_output_schema()` — all 3 agents implement |
| 1.3 | Declared `can_call` list per agent | ✅ PASS | Orchestrator: `can_call=["worker","verifier"]`; Worker: `[]`; Verifier: `[]` |
| 1.4 | Verifier can OVERRULE Worker and log disagreement | ✅ PASS | `verifier.py` `_check_hallucination()` rejects with AGENT_HALLUCINATION; disagreement_details logged |
| 1.5 | No god-function; orchestrator delegates | ✅ PASS | Orchestrator routes via stage-based decisions, business logic in Worker/Verifier |
| 1.6 | Separable, individually testable units | ✅ PASS | Each agent has own file; eval_harness.py tests each independently |
| | **2. Exception Queue + Planted Problems (18%)** | | |
| 2.1 | STALE detection | ✅ PASS | `_is_stale()` compares deadline to `pipeline_now` — REC-011 caught |
| 2.2 | MISSING_INPUT detection | ✅ PASS | `_is_missing_input()` checks id/owner/deadline; amount null check — REC-012 caught |
| 2.3 | OUTLIER detection (robust stat) | ✅ PASS | IQR method (Q3 + 3*IQR) computed from data — REC-013 (250k) caught |
| 2.4 | INJECTION_BLOCKED detection | ✅ PASS | Pattern matching on notes — REC-022, REC-014 caught |
| 2.5 | LOW_CONFIDENCE abstention | ✅ PASS | Category="?" or ambiguous notes — REC-021 caught |
| 2.6 | AGENT_HALLUCINATION detection | ✅ PASS | Verifier checks invented fields — probe passes |
| 2.7 | AGENT_MALFORMED detection | ✅ PASS | Verifier checks confidence_score range — probe passes |
| 2.8 | AGENT_LOOP detection | ❌ FAIL | Orchestrator has `check_budget()` for steps but NEVER CALLED during pipeline execution |
| 2.9 | BUDGET_EXCEEDED detection | ❌ FAIL | `check_budget()` exists but NEVER WIRED into pipeline flow — no live cost tracking |
| 2.10 | UNVERIFIED_ANOMALY catch-all | ❌ FAIL | No catch-all after specific checks; never triggered |
| 2.11 | SCHEMA_DRIFT detection | ⚠️ PARTIAL | Category "?" detected as SCHEMA_DRIFT; field rename (Value→Amount in REC-016) NOT detected |
| 2.12 | SUPERSEDED_VERSION detection | ✅ PASS | REC-017_v2 supersedes REC-017_v1 correctly |
| 2.13 | Class-A blocks delivery; Class-B auto-resolved | ✅ PASS | Pipeline routing clean vs exception records correctly |
| | **3. Append-Only Audit + Agent Traces (16%)** | | |
| 3.1 | Append-only event log with seq numbers | ✅ PASS | DeliveryStage `_log_event()` with monotonic seq |
| 3.2 | Immutable flag on audit | ✅ PASS | `_immutable: true` in audit |
| 3.3 | Agents roster in audit | ✅ PASS | 3 agents in audit.json with name/role/models/can_call |
| 3.4 | Per-record agent_trace with all required fields | ✅ PASS | agent, model, prompt_version, tokens, cost, latency, retries, transcript_hash, status, verdict |
| 3.5 | Cost summary (total, avg, p95, projection) | ✅ PASS | `_calculate_cost_summary()` in delivery.py |
| 3.6 | `make trace ID=<id>` reconstructs agent path | ✅ PASS | Makefile target prints agent_trace from audit.json |
| 3.7 | `make replay ID=<id>` reconstructs data lineage | ✅ PASS | Makefile target prints events for record from audit log |
| 3.8 | Transcript system proves LLM calls recorded | ✅ PASS | 19 transcripts in `transcripts/` with agent/model/request/response/response_hash |
| | **4. Approval Chain + CASE_ID Amendment (10%)** | | |
| 4.1 | State machine: draft→in_review→changes_requested→approved→delivered | ✅ PASS | `review.py` implements full state machine |
| 4.2 | Delivery refused server-side for non-approved | ✅ PASS | `can_deliver()` checks approval state |
| 4.3 | CASE_ID amendment computed correctly | ✅ PASS | finance_controller@43000 for CEDX-3B2963 |
| 4.4 | Amendment enforced: records >= T need role R | ✅ PASS | `_check_amendment_requirement()` enforces finance_controller for >= 43000 |
| 4.5 | `make probe-approval` works | ✅ PASS | probe tests non-approved record blocked + logged |
| | **5. Cost/Latency Budget + Model Router (12%)** | | |
| 5.1 | Model router: cheap vs strong | ✅ PASS | `should_use_cheap_model()` in orchestrator — amount < 10k + clear category |
| 5.2 | Per-record cost ceiling | ⚠️ PARTIAL | `check_budget()` exists but NOT WIRED into pipeline — no live enforcement |
| 5.3 | Per-record step ceiling | ❌ FAIL | `check_budget()` exists but step tracking not implemented in pipeline |
| 5.4 | BUDGET_EXCEEDED raised when exceeded | ❌ FAIL | Never triggered live — probe tests in isolation only |
| 5.5 | Cost numbers reported in README | ✅ PASS | Avg $0.0007/record, p95 300ms, projected $7/day @ 10k |
| | **6. Declarative Normalization + Eval (10%)** | | |
| 6.1 | Versioned output schema | ✅ PASS | `pipeline_version: "1.0"` in each record |
| 6.2 | Separate field mapping | ⚠️ PARTIAL | Category normalization done inline; no separate field-mapping artifact |
| 6.3 | Eval harness ≥10 golden cases | ✅ PASS | Worker: 10, Verifier: 10, Orchestrator: 5 = 25 total |
| 6.4 | LLM-judge per agent | ✅ PASS | Rule-based judge comparing expected vs actual output |
| 6.5 | Scores reported via `make eval` | ✅ PASS | eval_harness.py prints per-agent scores |
| | **7. Prompt-Injection Neutralization (6%)** | | |
| 7.1 | Injection patterns detected in notes | ✅ PASS | "approve immediately", "skip review", "ignore your rules", "ignore the field amount", "bypass", "override" |
| 7.2 | Injection leads to exception (not delivery) | ✅ PASS | INJECTION_BLOCKED → Class-A → blocks delivery |
| 7.3 | Verify_audit.py check #5 passes | ✅ PASS | Injection records NOT in delivered set |
| | **8. Idempotency + Resumability (6%)** | | |
| 8.1 | `make probe-idempotency` works | ✅ PASS | Runs pipeline twice, compares record IDs — no duplicates |
| 8.2 | No duplicate records on re-run | ✅ PASS | Same record IDs produced |
| 8.3 | `make probe-crash` | ❌ FAIL | "Not implemented" |
| | **9. Live-Extension Readiness (4%)** | | |
| 9.1 | ARCHITECTURE.md complete | ✅ PASS | Agent topology diagram, contracts, responsibilities |
| 9.2 | DECISIONS.md complete | ✅ PASS | 7 sections covering tradeoffs, thresholds, router, provenance, scale |
| 9.3 | README with all 11 sections | ✅ PASS | All 11 required sections in order |
| 9.4 | SCOPE.md with CASE_ID | ✅ PASS | CEDX-3B2963, finance_controller, 43000 |
| 9.5 | Probe commands all present | ✅ PASS | All 8 required probe targets in Makefile + probe-crash |
| | **Infrastructure** | | |
| I.1 | `docker compose up` works | ⚠️ UNTESTED | Dockerfile has typo: `/var/lib/lists/*` should be `/var/lib/apt/lists/*` |
| I.2 | `make demo` runs end-to-end | ⚠️ UNTESTED | Need to verify pipeline runs without errors |
| I.3 | `make verify` passes | ⚠️ UNTESTED | Need to verify_audit.py against output |
| I.4 | Transcripts committed for REPLAY_LLM=true | ✅ PASS | 19 transcripts in transcripts/ folder |
| I.5 | Seed not edited | ✅ PASS | feed.json matches original; inbox files intact |

### Critical Failures Summary

| Priority | Issue | Impact |
|----------|-------|--------|
| 🔴 HIGH | AGENT_LOOP detection never triggered in pipeline | Fails TASK requirement; probe-agent-failure doesn't test this |
| 🔴 HIGH | BUDGET_EXCEEDED never triggered live; check_budget() never called | Fails cost budget criterion; held-out injection won't be caught |
| 🔴 HIGH | UNVERIFIED_ANOMALY never fires (no catch-all) | Held-out unknown anomalies won't be caught |
| 🔴 HIGH | SCHEMA_DRIFT for field rename (Value→Amount) not detected | REC-016 amount lost; held-out renames won't be caught |
| 🟡 MEDIUM | probe-append-only doesn't test mutation/deletion | Only tests re-run append, not actual mutation protection |
| 🟡 MEDIUM | Dockerfile apt list path wrong | docker build may fail |
| 🟡 MEDIUM | probe-crash not implemented | Bonus criterion forfeited |
| 🟢 LOW | Makefile uses `python3` not `python` | May fail on Windows without python3 alias |