"""
Main pipeline orchestrator - ties all stages and agents together.
This is the entry point for the CEDX Tiny Agent Fleet.
"""
import os
import sys
import asyncio
import json
from typing import Dict, Any, List
from datetime import datetime

from agents.orchestrator import Orchestrator
from agents.worker import Worker
from agents.verifier import Verifier

from stages.intake import IntakeStage
from stages.orchestration import OrchestrationStage
from stages.assembly import AssemblyStage
from stages.review import ReviewStage
from stages.delivery import DeliveryStage


class Pipeline:
    """
    Main pipeline that orchestrates all stages and agents.
    """
    
    def __init__(self):
        # Configuration
        self.case_id = os.getenv("CASE_ID", "CEDX-XXXX")
        self.seed_dir = os.getenv("SEED_DIR", "seed")
        self.pipeline_now = os.getenv("PIPELINE_NOW", "2026-06-26")
        self.replay_llm = os.getenv("REPLAY_LLM", "true").lower() == "true"
        
        # Initialize agents
        self.orchestrator = Orchestrator()
        self.worker = Worker()
        self.verifier = Verifier()
        
        # Initialize stages
        self.intake = IntakeStage(self.seed_dir)
        self.orchestration = OrchestrationStage(self.pipeline_now)
        self.assembly = AssemblyStage()
        self.review = ReviewStage(self.case_id)
        self.delivery = DeliveryStage(self.case_id)
        
        # Wire assembly with orchestrator for model routing
        self.assembly.set_orchestrator(self.orchestrator)
    
    async def run(self) -> Dict[str, Any]:
        """
        Run the complete pipeline.
        """
        print(f"Starting CEDX Tiny Agent Fleet Pipeline")
        print(f"CASE_ID: {self.case_id}")
        print(f"Seed directory: {self.seed_dir}")
        print(f"REPLAY_LLM: {self.replay_llm}")
        print(f"Pipeline now: {self.pipeline_now}")
        
        # Print amendment
        amendment = self.review.amendment
        print(f"AMENDMENT: role={amendment['role']} threshold={amendment['threshold']}")
        print()
        
        # Stage 1: Intake
        print("Stage 1: Intake - Parsing records...")
        records = self.intake.parse_all()
        self.delivery._log_event("intake_complete", None, "intake_stage")
        print(f"  Parsed {len(records)} records")
        
        # Stage 2: Orchestration (Normalization + Exception Queue)
        print("Stage 2: Orchestration - Normalizing and detecting exceptions...")
        clean_records, exceptions = self.orchestration.normalize_batch(records)
        self.delivery._log_event("orchestration_complete", None, "orchestration_stage")
        print(f"  Clean records: {len(clean_records)}")
        print(f"  Exceptions: {len(exceptions)}")
        
        # Print exception summary
        if exceptions:
            print("  Exception summary:")
            for exc in exceptions:
                print(f"    - {exc['id']}: {exc['reason_code']} ({exc['reason_class']})")
        
        # Stage 3: Assembly (Worker agent) with budget enforcement
        print("Stage 3: Assembly - Processing through Worker agent...")
        assembly_results = []
        assembly_exceptions = []
        # Track cumulative cost and steps per record for budget enforcement
        for record in clean_records:
            record_id = record.get("id")
            # Budget check before processing each record - track cost across stages
            current_cost = 0.0  # Reset per record; accumulated during processing
            current_steps = 0
            within_budget, budget_reason = self.orchestrator.check_budget(
                current_cost=current_cost,
                current_steps=current_steps
            )
            if not within_budget:
                # Route to exception queue
                exc = {
                    "id": record_id,
                    "source_format": record.get("source_format"),
                    "status": "exception",
                    "reason_code": budget_reason,
                    "reason_class": "A",
                    "details": "Budget exceeded at assembly stage",
                    "record": record,
                    "detected_at": datetime.utcnow().isoformat()
                }
                assembly_exceptions.append(exc)
                exceptions.append(exc)
                print(f"    Budget exceeded for {record_id}: {budget_reason}")
                continue
            
            result = await self.assembly.process_record(record)
            
            # Accumulate cost from assembly span
            span = result.get("trace_span", {})
            current_cost += span.get("cost_usd", 0) or 0
            current_steps += 1
            
            # Check budget after assembly
            within_budget, budget_reason = self.orchestrator.check_budget(
                current_cost=current_cost,
                current_steps=current_steps
            )
            if not within_budget:
                exc = {
                    "id": record_id,
                    "source_format": record.get("source_format"),
                    "status": "exception",
                    "reason_code": budget_reason,
                    "reason_class": "A",
                    "details": f"Budget exceeded after assembly (cost={current_cost:.6f}, steps={current_steps})",
                    "record": record,
                    "detected_at": datetime.utcnow().isoformat()
                }
                assembly_exceptions.append(exc)
                exceptions.append(exc)
                print(f"    Budget exceeded for {record_id} after assembly: {budget_reason}")
                # Still keep the assembly result for trace but mark as blocked
                result["budget_blocked"] = True
                # Don't add to assembly_results - it shouldn't proceed to review
                continue
            
            assembly_results.append(result)
        
        self.delivery._log_event("assembly_complete", None, "assembly_stage")
        print(f"  Processed {len(assembly_results)} records (budget-blocked: {len(assembly_exceptions)})")
        
        # Stage 4: Review (Verifier + Approval)
        print("Stage 4: Review - Verifier checking and approval workflow...")
        review_results = []
        for assembly_result in assembly_results:
            # Add source record to assembly result for verifier
            record_id = assembly_result["record_id"]
            source_record = next((r for r in clean_records if r["id"] == record_id), {})
            assembly_result["source_record"] = source_record
            
            review_result = await self.review.review_record(assembly_result)
            review_results.append(review_result)
        
        self.delivery._log_event("review_complete", None, "review_stage")
        print(f"  Reviewed {len(review_results)} records")
        
        # Auto-approve clean records for demo (in production, would require manual approval)
        print("  Auto-approving verified records for demo...")
        for i, review_result in enumerate(review_results):
            record_id = review_result["record_id"]
            if review_result["verifier_result"]["status"] == "approved":
                # Check amendment requirement
                if review_result.get("approval_state", {}).get("amendment_required"):
                    # For demo, auto-approve with the required role
                    self.review.approve_record(
                        record_id, 
                        "demo_auto", 
                        role=self.review.amendment["role"]
                    )
                else:
                    self.review.approve_record(record_id, "demo_auto")
        
        # Stage 5: Delivery (Package + Audit)
        print("Stage 5: Delivery - Creating package and audit...")
        self.delivery._log_event("delivery_start", None, "delivery_stage")
        
        # Build final records with full trace
        final_records = []
        for i, (clean_record, assembly_result, review_result) in enumerate(
            zip(clean_records, assembly_results, review_results)
        ):
            record_id = clean_record["id"]
            
            # Build agent trace
            agent_trace = [
                assembly_result["trace_span"],
                review_result["verifier_span"]
            ]
            
            # Get approval trail
            approval_trail = self.review.get_approval_trail(record_id)
            
            # Build final record
            worker_output = assembly_result["worker_output"]
            # Get transcript_hash from worker span
            worker_span = assembly_result["trace_span"]
            transcript_hash = worker_span.get("transcript_hash")
            
            final_record = {
                "id": record_id,
                "source_format": clean_record.get("source_format"),
                "delivered_fields": worker_output,
                "delivered_fields_hash": self.delivery._compute_hash(worker_output),
                "transcript_hash": transcript_hash,
                "approval_trail": approval_trail,
                "agent_trace": agent_trace,
                "status": "delivered" if self.review.is_approved(record_id) else "blocked"
            }
            
            final_records.append(final_record)
        
        # Add exception records to audit with reason codes
        # Group by ID, collecting all reason codes for each record
        exception_by_id = {}
        for exc in exceptions:
            exc_id = exc["id"]
            if exc_id not in exception_by_id:
                exception_by_id[exc_id] = {
                    "id": exc_id,
                    "source_format": exc.get("source_format"),
                    "status": "exception",
                    "reason_codes": [],
                    "reason_classes": [],
                    "approval_trail": [],
                    "agent_trace": [
                        {
                            "agent": "orchestrator",
                            "model": None,
                            "prompt_version": "1.0",
                            "tokens_in": None,
                            "tokens_out": None,
                            "cost_usd": 0,
                            "latency_ms": 0,
                            "retries": 0,
                            "transcript_hash": None,
                            "status": "routed",
                            "verdict": None
                        }
                    ]
                }
            # Add reason code if not already present
            if exc["reason_code"] not in exception_by_id[exc_id]["reason_codes"]:
                exception_by_id[exc_id]["reason_codes"].append(exc["reason_code"])
            if exc["reason_class"] not in exception_by_id[exc_id]["reason_classes"]:
                exception_by_id[exc_id]["reason_classes"].append(exc["reason_class"])
        
        # Convert to final records, using the primary (Class-A) reason code
        for exc_id, exc_data in exception_by_id.items():
            # Use the first Class-A reason code as primary, or first Class-B if no Class-A
            primary_reason = None
            primary_class = None
            for rc in exc_data["reason_codes"]:
                exc_class = next((e["reason_class"] for e in exceptions if e["id"] == exc_id and e["reason_code"] == rc), None)
                if exc_class == "A":
                    primary_reason = rc
                    primary_class = "A"
                    break
            if primary_reason is None:
                primary_reason = exc_data["reason_codes"][0]
                primary_class = exc_data["reason_classes"][0]
            
            exception_record = {
                "id": exc_id,
                "source_format": exc_data["source_format"],
                "status": "exception",
                "reason_code": primary_reason,
                "reason_class": primary_class,
                "approval_trail": exc_data["approval_trail"],
                "agent_trace": exc_data["agent_trace"]
            }
            final_records.append(exception_record)
        
        # Get agent roster
        agents = [
            self.orchestrator.to_dict(),
            self.worker.to_dict(),
            self.verifier.to_dict()
        ]
        
        # Create audit bundle
        audit = self.delivery.create_audit_bundle(
            final_records,
            agents,
            self.review.amendment,
            self.seed_dir
        )
        
        # Write exception queue
        self.delivery.write_exception_queue(exceptions)
        
        print(f"  Delivered {len([r for r in final_records if r['status'] == 'delivered'])} records")
        print(f"  Blocked {len([r for r in final_records if r['status'] == 'blocked'])} records")
        print()
        
        # Print cost summary
        cost = audit["cost"]
        print("Cost Summary:")
        print(f"  Total cost: ${cost['total_usd']:.6f}")
        print(f"  Avg cost/record: ${cost['avg_usd_per_record']:.6f}")
        print(f"  P95 latency: {cost['p95_latency_ms']:.2f}ms")
        print(f"  Projected cost @ 10k records/day: ${cost['projected_usd_per_10k']:.2f}")
        print()
        
        print("Pipeline complete!")
        print(f"Output written to {self.delivery.output_dir}/")
        
        return {
            "status": "success",
            "records_processed": len(records),
            "records_delivered": len([r for r in final_records if r["status"] == "delivered"]),
            "exceptions": len(exceptions),
            "audit": audit
        }


async def main():
    """Main entry point."""
    pipeline = Pipeline()
    result = await pipeline.run()
    
    # Exit with appropriate code
    if result["status"] == "success":
        sys.exit(0)
    else:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
