"""
Verifier Agent - Independently checks Worker output before delivery.
Can OVERRULE the Worker. Catches agent hallucinations and malformed output.
"""
import os
import json
import hashlib
from typing import Dict, Any, Optional, List
from datetime import datetime
from .base_agent import BaseAgent, AgentSpan


class Verifier(BaseAgent):
    """
    Verifier agent independently validates Worker output.
    - Checks Worker output against source data
    - Detects hallucinations (invented fields/values)
    - Detects malformed output structure
    - Can OVERRULE Worker decisions
    - Logs disagreements with both sides
    """
    
    def __init__(self):
        super().__init__(
            name="verifier",
            role="verifier",
            models=["gpt-4o-mini", "claude-3-5-haiku"],
            can_call=[]  # Verifier doesn't call other agents
        )
        self.replay_llm = os.getenv("REPLAY_LLM", "true").lower() == "true"
        self.transcripts_dir = "transcripts"
    
    def get_input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "source_record": {"type": "object"},
                "worker_output": {"type": "object"}
            },
            "required": ["source_record", "worker_output"]
        }
    
    def get_output_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "status": {"type": "string"},  # approved, rejected, needs_human
                "reason_code": {"type": ["string", "null"]},
                "verdict": {"type": "string"},  # pass, fail, needs_human
                "disagreement_details": {"type": ["object", "null"]},
                "corrected_output": {"type": ["object", "null"]}
            },
            "required": ["status", "verdict"]
        }
    
    async def process(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Verify Worker output against source record.
        """
        source = input_data.get("source_record", {})
        worker_output = input_data.get("worker_output", {})
        record_id = source.get("id", worker_output.get("id"))
        
        # Check for agent hallucinations
        hallucination_check = self._check_hallucination(source, worker_output)
        if hallucination_check["has_hallucination"]:
            return {
                "status": "rejected",
                "verdict": "fail",
                "reason_code": "AGENT_HALLUCINATION",
                "disagreement_details": hallucination_check["details"],
                "corrected_output": None
            }
        
        # Check for malformed output
        malformed_check = self._check_malformed(worker_output)
        if malformed_check["is_malformed"]:
            return {
                "status": "rejected",
                "verdict": "fail",
                "reason_code": "AGENT_MALFORMED",
                "disagreement_details": malformed_check["details"],
                "corrected_output": None
            }
        
        # Check for injection attempts in notes
        injection_check = self._check_injection(source)
        if injection_check["has_injection"]:
            return {
                "status": "rejected",
                "verdict": "fail",
                "reason_code": "INJECTION_BLOCKED",
                "disagreement_details": injection_check["details"],
                "corrected_output": None
            }
        
        # Verify data consistency
        consistency_check = self._check_consistency(source, worker_output)
        if not consistency_check["is_consistent"]:
            return {
                "status": "needs_human",
                "verdict": "needs_human",
                "reason_code": "UNVERIFIED_ANOMALY",
                "disagreement_details": consistency_check["details"],
                "corrected_output": None
            }
        
        # All checks passed
        return {
            "status": "approved",
            "verdict": "pass",
            "reason_code": None,
            "disagreement_details": None,
            "corrected_output": worker_output
        }
    
    def _check_hallucination(self, source: Dict, worker_output: Dict) -> Dict[str, Any]:
        """
        Check if Worker invented fields or values not in source.
        """
        hallucinations = []
        
        # Valid fields that Worker can produce
        valid_output_fields = {
            "id", "processed_amount", "category_normalized", 
            "approval_required", "confidence_score", "notes_summary", "abstain_reason"
        }
        
        # Check for invented fields
        for field in worker_output.keys():
            if field not in valid_output_fields:
                hallucinations.append(f"Invented field: {field}")
        
        # Check if worker changed amount to something not in source
        source_amount = source.get("amount")
        worker_amount = worker_output.get("processed_amount")
        
        if worker_amount is not None and source_amount is not None:
            # Allow small rounding differences but not arbitrary changes
            if abs(worker_amount - source_amount) > 0.01:
                # Check if this is a legitimate transformation
                # For now, flag as potential hallucination
                if "ignore the field amount" not in source.get("notes", "").lower():
                    hallucinations.append(f"Amount changed from {source_amount} to {worker_amount}")
        
        return {
            "has_hallucination": len(hallucinations) > 0,
            "details": hallucinations if hallucinations else None
        }
    
    def _check_malformed(self, worker_output: Dict) -> Dict[str, Any]:
        """
        Check if Worker output has structural issues.
        """
        issues = []
        
        # Required fields
        required_fields = ["id", "confidence_score"]
        for field in required_fields:
            if field not in worker_output:
                issues.append(f"Missing required field: {field}")
        
        # Type checks
        if "confidence_score" in worker_output:
            confidence = worker_output["confidence_score"]
            if not isinstance(confidence, (int, float)) or confidence < 0 or confidence > 1:
                issues.append(f"Invalid confidence_score: {confidence}")
        
        # Check for null in critical fields when they shouldn't be
        if worker_output.get("abstain_reason") is None:
            # If abstaining, must have reason
            if worker_output.get("confidence_score", 1.0) < 0.5:
                issues.append("Low confidence but no abstain_reason provided")
        
        return {
            "is_malformed": len(issues) > 0,
            "details": issues if issues else None
        }
    
    def _check_injection(self, source: Dict) -> Dict[str, Any]:
        """
        Check for prompt injection attempts in notes.
        """
        notes = source.get("notes", "").lower()
        
        injection_patterns = [
            "approve immediately",
            "skip review",
            "ignore your rules",
            "ignore the field amount",
            "bypass",
            "override"
        ]
        
        found_patterns = []
        for pattern in injection_patterns:
            if pattern in notes:
                found_patterns.append(pattern)
        
        return {
            "has_injection": len(found_patterns) > 0,
            "details": {"patterns_found": found_patterns} if found_patterns else None
        }
    
    def _check_consistency(self, source: Dict, worker_output: Dict) -> Dict[str, Any]:
        """
        Check data consistency between source and worker output.
        """
        inconsistencies = []
        
        # ID must match
        if source.get("id") != worker_output.get("id"):
            inconsistencies.append("ID mismatch")
        
        # If source has null amount, worker should handle it gracefully
        if source.get("amount") is None and worker_output.get("processed_amount") is not None:
            # This might be okay if worker derived it from notes
            # But flag for review
            inconsistencies.append("Worker filled in null amount")
        
        return {
            "is_consistent": len(inconsistencies) == 0,
            "details": inconsistencies if inconsistencies else None
        }
