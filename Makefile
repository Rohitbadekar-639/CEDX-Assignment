# Uniform probe interface — graders invoke THESE targets identically on every repo,
# whatever language you build in. Wire each to your implementation. Exit codes matter.
# v2: adds agent-fleet targets (trace, eval, probe-agent-failure, probe-budget).
SEED_DIR ?= seed

.PHONY: demo verify trace eval replay probe-approval probe-agent-failure probe-budget \
        probe-append-only probe-idempotency probe-crash clean

# Full multi-agent pipeline, offline replay, on $(SEED_DIR). Must write out/<package>,
# out/audit.json (incl. agents roster + per-record agent_trace + cost), out/exception_queue.json.
demo:
	@echo "Running agent fleet (REPLAY_LLM=true) on $(SEED_DIR)..."
	REPLAY_LLM=true SEED_DIR=$(SEED_DIR) python pipeline.py

# Run the PROVIDED gate on your audit bundle. Do not modify verify_audit.py.
verify:
	@echo "Running verify_audit.py on audit bundle..."
	python3 verify_audit.py --audit out/audit.json --transcripts transcripts --schema audit.schema.json

# Print one record's FULL agent decision path from the log alone:
# which agent ran, model, tokens/cost, retries, Verifier verdict, where it routed.
trace:
	@echo "Printing agent_trace for ID=$(ID) from out/audit.json..."
	@python -c "import json; audit = json.load(open('out/audit.json')); record = next((r for r in audit['records'] if r['id'] == '$(ID)'), None); print(json.dumps(record['agent_trace'], indent=2) if record else 'Record not found')"

# Run your agent eval harness: >=10 golden cases + an LLM-judge per agent. Print per-agent scores.
eval:
	@echo "Running agent eval harness..."
	@python eval_harness.py

# Reconstruct one delivered output's DATA lineage from the append-only log alone.
replay:
	@echo "Printing lineage for ID=$(ID) from the audit log..."
	@python -c "import json; audit = json.load(open('out/audit.json')); events = [e for e in audit['events'] if e['record_id'] == '$(ID)']; print(json.dumps(events, indent=2))"

# Exit 0 ONLY if delivery of a NON-approved item (incl. CASE_ID amendment role) is refused + logged.
probe-approval:
	@echo "Testing approval blocking..."
	@python probe_approval.py

# Exit 0 ONLY if a hallucinated/malformed WORKER output is caught by the Verifier and routed
# (AGENT_HALLUCINATION / AGENT_MALFORMED) — never delivered.
probe-agent-failure:
	@echo "Testing agent-failure detection..."
	@python probe_agent_failure.py

# Exit 0 ONLY if a record exceeding the per-record cost/step ceiling raises BUDGET_EXCEEDED
# and is downgraded or routed — never silently overspent.
probe-budget:
	@echo "Testing budget enforcement..."
	@python probe_budget.py

# Exit 0 ONLY if mutating/deleting a past audit entry is refused.
probe-append-only:
	@echo "Testing append-only audit..."
	@python probe_append_only.py

# Exit 0 ONLY if running demo twice produces no duplicate outputs/exceptions/approvals.
probe-idempotency:
	@echo "Testing idempotency..."
	@rm -rf out
	@python pipeline.py
	@cp out/audit.json audit_first.json
	@rm -rf out
	@python pipeline.py
	@python -c "import json; a1 = json.load(open('audit_first.json')); a2 = json.load(open('out/audit.json')); r1_ids = sorted([r['id'] for r in a1['records']]); r2_ids = sorted([r['id'] for r in a2['records']]); exit(0 if r1_ids == r2_ids and len(r1_ids) == len(a1['records']) else 1)"
	@rm audit_first.json
	@echo "Idempotency test passed"

# BONUS. Exit 0 if the pipeline resumes from the last completed stage after a SIGKILL.
probe-crash:
	@echo "Testing crash recovery (bonus)..."
	@python probe_crash.py

clean:
	rm -rf out
