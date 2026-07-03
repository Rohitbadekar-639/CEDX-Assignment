"""
Assembly Stage - Worker agent drafts structured/branded output.
Model router selects cheap vs strong model. Enforces structured output.
"""
import os
from typing import Dict, Any, List, Optional
from datetime import datetime
import hashlib
import json
from agents.worker import Worker


class AssemblyStage:
    """
    Assembly stage uses Worker agent to draft structured output.
    - Model router: cheap model for easy records, strong for complex
    - Enforced structured output with retry/repair
    - Abstain path for ambiguous records
    - Records all LLM calls for traceability
    """
    
    def __init__(self):
        self.worker = Worker()
        self.orchestrator = None  # Will be set for model routing
    
    def set_orchestrator(self, orchestrator):
        """Set orchestrator for model routing decisions."""
        self.orchestrator = orchestrator
    
    async def process_record(self, record: Dict[str, Any]) -> Dict[str, Any]:
        """
        Process a single record through Worker agent.
        Returns result with agent trace span.
        """
        # Get model routing decision
        use_cheap_model = True
        if self.orchestrator:
            use_cheap_model = self.orchestrator.should_use_cheap_model(record)
        
        # Prepare input for worker
        worker_input = {
            **record,
            "use_cheap_model": use_cheap_model
        }
        
        # Process through worker
        start_time = datetime.utcnow()
        worker_output = await self.worker.process(worker_input)
        end_time = datetime.utcnow()
        
        # Calculate latency
        latency_ms = (end_time - start_time).total_seconds() * 1000
        
        # Create agent trace span
        span = {
            "agent": "worker",
            "model": self.worker.cheap_model if use_cheap_model else self.worker.strong_model,
            "prompt_version": self.worker.prompt_version,
            "tokens_in": None,  # Would be populated from real LLM call
            "tokens_out": None,
            "cost_usd": self._estimate_cost(use_cheap_model),
            "latency_ms": latency_ms,
            "retries": 0,
            "transcript_hash": self._get_transcript_hash(record.get("id")),
            "status": "ok" if worker_output.get("abstain_reason") is None else "abstained"
        }
        
        # Combine output with trace
        result = {
            "record_id": record.get("id"),
            "worker_output": worker_output,
            "trace_span": span,
            "use_cheap_model": use_cheap_model
        }
        
        return result
    
    async def process_batch(self, records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Process a batch of records."""
        results = []
        for record in records:
            result = await self.process_record(record)
            results.append(result)
        return results
    
    def _estimate_cost(self, use_cheap: bool) -> float:
        """Estimate cost for LLM call."""
        # Rough estimates in USD
        if use_cheap:
            return 0.0005  # ~$0.0005 for cheap model
        else:
            return 0.005  # ~$0.005 for strong model
    
    def _get_transcript_hash(self, record_id: str) -> Optional[str]:
        """Get hash of transcript if it exists."""
        import glob
        # Try to find transcript by record_id first (old format)
        transcript_path = f"transcripts/{record_id}_worker.json"
        try:
            with open(transcript_path, 'r') as f:
                transcript = json.load(f)
            return transcript.get("response_hash")
        except FileNotFoundError:
            pass
        
        # Try to find by searching all transcripts and matching request.id
        try:
            for tf in glob.glob("transcripts/*.json"):
                with open(tf, 'r') as f:
                    transcript = json.load(f)
                if transcript.get("request", {}).get("id") == record_id:
                    # Return the response_hash which should match the filename
                    return transcript.get("response_hash")
        except Exception:
            pass
        
        return None
