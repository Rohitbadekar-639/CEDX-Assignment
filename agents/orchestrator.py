"""
Orchestrator Agent - Coordinates the fleet, enforces budgets, routes exceptions.
This agent owns the run and delegates to Worker and Verifier.
"""
import os
from typing import Dict, Any, List, Optional
from .base_agent import BaseAgent, AgentSpan


class Orchestrator(BaseAgent):
    """
    Orchestrator manages the overall pipeline execution.
    - Decides which agent handles each record
    - Enforces step and cost budgets
    - Routes exceptions to appropriate handlers
    - Does NOT contain business logic - delegates to specialists
    """
    
    def __init__(self):
        super().__init__(
            name="orchestrator",
            role="orchestrator",
            models=[],  # Orchestrator doesn't call LLMs directly
            can_call=["worker", "verifier"]
        )
        self.max_cost_per_record = float(os.getenv("MAX_COST_USD_PER_RECORD", "0.50"))
        self.max_steps_per_record = int(os.getenv("MAX_STEPS_PER_RECORD", "10"))
    
    def get_input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "record": {"type": "object"},
                "stage": {"type": "string"}
            },
            "required": ["record", "stage"]
        }
    
    def get_output_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "next_agent": {"type": "string"},
                "decision": {"type": "string"},
                "reason": {"type": "string"}
            },
            "required": ["next_agent", "decision"]
        }
    
    async def process(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Decide which agent should handle the record next.
        """
        record = input_data.get("record", {})
        stage = input_data.get("stage", "intake")
        
        # Stage-based routing
        if stage == "intake":
            return {"next_agent": "worker", "decision": "proceed", "reason": "Ready for assembly"}
        
        elif stage == "assembly":
            return {"next_agent": "verifier", "decision": "proceed", "reason": "Worker completed, verify"}
        
        elif stage == "verification":
            # Check if verifier approved or rejected
            verifier_result = input_data.get("verifier_result", {})
            if verifier_result.get("status") == "approved":
                return {"next_agent": "delivery", "decision": "proceed", "reason": "Verified and approved"}
            elif verifier_result.get("status") == "rejected":
                return {"next_agent": "exception", "decision": "route", "reason": verifier_result.get("reason_code")}
            else:
                return {"next_agent": "worker", "decision": "retry", "reason": "Verifier requested retry"}
        
        elif stage == "exception":
            return {"next_agent": None, "decision": "route", "reason": "Routed to exception queue"}
        
        return {"next_agent": None, "decision": "unknown", "reason": "Unknown stage"}
    
    def check_budget(self, current_cost: float, current_steps: int) -> tuple[bool, Optional[str]]:
        """
        Check if record exceeds cost or step budget.
        Returns (within_budget, reason_code) tuple.
        """
        if current_cost >= self.max_cost_per_record:
            return False, "BUDGET_EXCEEDED"
        
        if current_steps >= self.max_steps_per_record:
            return False, "BUDGET_EXCEEDED"
        
        return True, None
    
    def should_use_cheap_model(self, record: Dict[str, Any]) -> bool:
        """
        Model router decision: use cheap model for simple records.
        Escalate to strong model for complex/high-value records.
        """
        amount = record.get("amount", 0)
        notes = record.get("notes", "").lower()
        
        # Use cheap model for:
        # - Low value amounts (< 10000)
        # - Standard categories (ONBOARDING, RENEWAL, REPORT, REVIEW)
        # - No ambiguity indicators in notes
        if amount is not None and amount < 10000 and "unclear" not in notes and "ambiguous" not in notes:
            return True
        
        # Escalate for high-value or ambiguous records
        return False
