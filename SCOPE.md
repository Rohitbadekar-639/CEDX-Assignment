# SCOPE — push this during the live call (tracer checkpoint)

> Rename to `SCOPE.md`, fill in, commit + push during the Zoom. We record your
> GitHub **push receive-time** server-side as your authorship anchor.

- **Candidate name:** Rohit Badekar
- **CASE_ID (assigned live):** CEDX-3B2963
- **Industry chosen (from cedxsystems.com/workflows):** Financial Services - Invoice/Expense Approval Workflow
- **Tier:** Mid-market
- **Stack / language:** Python 3.11

## Amendment (compute from your CASE_ID)
```
H = sha256(CEDX-3B2963)
role R      = ["risk_officer","legal_counsel","compliance","finance_controller"][ int(H[0],16) % 4 ]
threshold T = 10000 + (int(H[1:3],16) % 50) * 1000
```
- **My role R:** finance_controller
- **My threshold T:** 43000

## What I will build (the 5 governed stages)
- [x] Sources/Intake (parse feed.json + inbox PDF/email)
- [ ] Orchestration (declarative normalize + exception queue, all reason codes)
- [ ] Assembly (LLM structured output + abstain path)
- [ ] Review (operator surface + approval state machine + my CASE_ID amendment)
- [ ] Delivery (branded package + append-only audit + replay)

## What I will deliberately NOT build (and why)
- Web UI for approvals — CLI surface is sufficient and meets requirements
- Real-time streaming — batch processing is appropriate for this workflow
- Multi-tenant isolation — single-tenant is acceptable for this scope
