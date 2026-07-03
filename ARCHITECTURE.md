# CEDX Tiny Agent Fleet - Architecture

## Agent Topology

```
┌─────────────────────────────────────────────────────────────────┐
│                        Orchestrator Agent                        │
│  Role: Coordination, Budget Enforcement, Exception Routing       │
│  Models: None (coordination only)                                │
│  Can Call: worker, verifier                                      │
│  Contract: Input(record, stage) → Output(next_agent, decision)   │
└────────────────────┬────────────────────────────────────────────┘
                     │
         ┌───────────┴───────────┐
         │                       │
         ▼                       ▼
┌──────────────────┐    ┌──────────────────┐
│   Worker Agent   │    │  Verifier Agent  │
│  Role: Assembly  │◄───┤  Role: Review    │
│  Models: gpt-4o- │    │  Models: gpt-4o- │
│  mini, gpt-4o    │    │  mini, haiku     │
│  Can Call: None  │    │  Can Call: None  │
└──────────────────┘    └──────────────────┘
```

## Agent Contracts

### 1. Orchestrator Agent

**Input Schema:**
```json
{
  "type": "object",
  "properties": {
    "record": {"type": "object"},
    "stage": {"type": "string"}
  },
  "required": ["record", "stage"]
}
```

**Output Schema:**
```json
{
  "type": "object",
  "properties": {
    "next_agent": {"type": "string"},
    "decision": {"type": "string"},
    "reason": {"type": "string"}
  },
  "required": ["next_agent", "decision"]
}
```

**Responsibilities:**
- Route records to appropriate agents based on stage
- Enforce per-record cost and step budgets
- Model routing decision (cheap vs strong model)
- Exception queue management

**Budget Enforcement:**
- `MAX_COST_USD_PER_RECORD`: $0.50 (default)
- `MAX_STEPS_PER_RECORD`: 10 (default)
- Raises `BUDGET_EXCEEDED` when exceeded

### 2. Worker Agent

**Input Schema:**
```json
{
  "type": "object",
  "properties": {
    "id": {"type": "string"},
    "owner": {"type": "string"},
    "deadline": {"type": "string"},
    "category": {"type": "string"},
    "amount": {"type": ["number", "null"]},
    "notes": {"type": "string"},
    "normalized_fields": {"type": "object"},
    "use_cheap_model": {"type": "boolean"}
  },
  "required": ["id", "owner", "deadline"]
}
```

**Output Schema:**
```json
{
  "type": "object",
  "properties": {
    "id": {"type": "string"},
    "processed_amount": {"type": ["number", "null"]},
    "category_normalized": {"type": "string"},
    "approval_required": {"type": "boolean"},
    "confidence_score": {"type": "number"},
    "notes_summary": {"type": "string"},
    "abstain_reason": {"type": ["string", "null"]}
  },
  "required": ["id", "confidence_score"]
}
```

**Responsibilities:**
- Draft structured output from normalized records
- Model router: cheap model for easy records, strong for complex
- Abstain on ambiguity (confidence < 0.5 or unclear data)
- Record all LLM calls to transcripts for replay

**Model Routing Policy:**
- Cheap model (gpt-4o-mini): amount < 10,000, clear category, no ambiguity
- Strong model (gpt-4o): amount >= 10,000 or ambiguous notes

### 3. Verifier Agent

**Input Schema:**
```json
{
  "type": "object",
  "properties": {
    "source_record": {"type": "object"},
    "worker_output": {"type": "object"}
  },
  "required": ["source_record", "worker_output"]
}
```

**Output Schema:**
```json
{
  "type": "object",
  "properties": {
    "status": {"type": "string"},
    "reason_code": {"type": ["string", "null"]},
    "verdict": {"type": "string"},
    "disagreement_details": {"type": ["object", "null"]},
    "corrected_output": {"type": ["object", "null"]}
  },
  "required": ["status", "verdict"]
}
```

**Responsibilities:**
- Independently validate Worker output against source
- Detect hallucinations (invented fields/values)
- Detect malformed output structure
- Detect prompt injection attempts
- Can OVERRULE Worker decisions
- Log disagreements with both sides

**Verification Checks:**
1. **Hallucination Check**: Worker invented fields not in valid_output_fields
2. **Malformed Check**: Missing required fields, invalid types, invalid ranges
3. **Injection Check**: Notes contain approval/skip/ignore patterns
4. **Consistency Check**: ID matches, amount changes are legitimate

## Verifier Overrules Worker

The Verifier can overrule the Worker in these scenarios:

1. **AGENT_HALLUCINATION**: Worker invents unsupported fields or values
   - Verifier status: `rejected`
   - Verdict: `fail`
   - Record routed to exception queue

2. **AGENT_MALFORMED**: Worker returns structurally invalid output
   - Verifier status: `rejected`
   - Verdict: `fail`
   - Record routed to exception queue

3. **INJECTION_BLOCKED**: Prompt injection detected in source notes
   - Verifier status: `rejected`
   - Verdict: `fail`
   - Record routed to exception queue

4. **UNVERIFIED_ANOMALY**: Data inconsistency that needs human review
   - Verifier status: `needs_human`
   - Verdict: `needs_human`
   - Record routed to exception queue

When Verifier overrules Worker, both outputs are logged in `disagreement_details`.

## 5-Stage Pipeline Under Agent Fleet

### Stage 1: Intake
- Parses `feed.json` (structured) and `inbox/` (PDF/email)
- Extracts: id, owner, deadline, category, amount, notes
- Adds: source_format, source_hash
- Output: List of raw records

### Stage 2: Orchestration
- Normalizes to canonical schema
- Detects Class-A blocking problems:
  - STALE (deadline passed)
  - MISSING_INPUT (required field null)
  - OUTLIER (IQR-based threshold)
  - INJECTION_BLOCKED (prompt patterns)
  - LOW_CONFIDENCE (ambiguous data)
- Detects Class-B auto-resolvable problems:
  - SCHEMA_DRIFT (field renamed)
  - SUPERSEDED_VERSION (duplicate ID)
- Routes to exception queue or assembly

### Stage 3: Assembly
- Worker agent processes each record
- Model router selects cheap vs strong model
- Abstains on ambiguity
- Records LLM calls to transcripts
- Output: Structured draft with confidence score

### Stage 4: Review
- Verifier agent independently checks Worker output
- Approval state machine: draft → in_review → changes_requested → approved → delivered
- CASE_ID amendment: records >= threshold require specific role approval
- Delivery refused server-side for non-approved items

### Stage 5: Delivery
- Creates branded output package
- Append-only audit.json with:
  - agents roster
  - per-record agent_trace
  - cost summary
  - events log
- Writes exception_queue.json
- Supports replay from audit log

## Agent Trace Structure

Each record has an `agent_trace` array with one span per agent step:

```json
{
  "agent": "worker",
  "model": "gpt-4o-mini",
  "prompt_version": "1.0",
  "tokens_in": 150,
  "tokens_out": 100,
  "cost_usd": 0.0005,
  "latency_ms": 250,
  "retries": 0,
  "transcript_hash": "sha256:...",
  "status": "ok",
  "verdict": null
}
```

## Budget and Router Decisions

**Budget Enforcement Location:** Orchestrator agent
- Checks cost before each LLM call)
- Checks step count before each agent invocation
- Raises `BUDGET_EXCEEDED` and routes to exception if exceeded

**Model Router Location:** Orchestrator agent (decision) + Worker agent (execution)
- Orchestrator's `should_use_cheap_model()` decides based on:
  - Amount < 10,000
  - Clear category (not "?" or "UNKNOWN")
  - No ambiguity in notes
- Worker uses this decision to select model

## File Structure

```
agents-fleet/
├── agents/
│   ├── __init__.py
│   ├── base_agent.py          # Base contract for all agents
│   ├── orchestrator.py        # Coordination agent
│   ├── worker.py              # Assembly agent
│   └── verifier.py            # Review agent
├── stages/
│   ├── __init__.py
│   ├── intake.py              # Parse feed.json + inbox
│   ├── orchestration.py       # Normalize + exception queue
│   ├── assembly.py            # Worker integration
│   ├── review.py              # Approval state machine
│   └── delivery.py            # Package + audit
├── transcripts/               # LLM call recordings
├── seed/                      # Input data (DO NOT EDIT)
├── out/                       # Runtime outputs
├── pipeline.py                # Main orchestrator
├── Makefile                   # Probe commands
├── docker-compose.yml         # Docker orchestration
└── Dockerfile                 # Container definition
```

## Typed Contracts Enforcement

All agents inherit from `BaseAgent` which enforces:
- `get_input_schema()` - must return JSON schema
- `get_output_schema()` - must return JSON schema
- `process()` - must implement async processing
- `create_span()` - creates trace spans
- `validate_input()` / `validate_output()` - schema validation

The `can_call` list is declared in each agent's `__init__` and logged in audit.json.
