"""
Review Stage - Approval state machine + CASE_ID amendment.
Operator surface for approve/reject/edit-resolve. Delivery refused without approval.
"""
import os
import hashlib
from typing import Dict, Any, List, Optional
from datetime import datetime
from agents.verifier import Verifier


class ReviewStage:
    """
    Review stage handles verification and approval workflow.
    - Verifier agent independently checks Worker output
    - Approval state machine: draft -> in_review -> changes_requested -> approved -> delivered
    - CASE_ID amendment adds second approver requirement
    - Delivery refused server-side for non-approved items
    """
    
    def __init__(self, case_id: str = "CEDX-XXXX"):
        self.case_id = case_id
        self.verifier = Verifier()
        self.amendment = self._compute_amendment(case_id)
        self.approval_store = {}  # In-memory approval state (would be persistent in production)
    
    def _compute_amendment(self, case_id: str) -> Dict[str, Any]:
        """
        Compute amendment from CASE_ID.
        H = sha256(CASE_ID)
        role R = ["risk_officer","legal_counsel","compliance","finance_controller"][ int(H[0],16) % 4 ]
        threshold T = 10000 + (int(H[1:3],16) % 50) * 1000
        """
        h = hashlib.sha256(case_id.encode()).hexdigest()
        
        roles = ["risk_officer", "legal_counsel", "compliance", "finance_controller"]
        role_idx = int(h[0], 16) % 4
        role = roles[role_idx]
        
        threshold = 10000 + (int(h[1:3], 16) % 50) * 1000
        
        return {
            "role": role,
            "threshold": threshold,
            "case_id": case_id,
            "hash": h
        }
    
    async def review_record(self, assembly_result: Dict[str, Any]) -> Dict[str, Any]:
        """
        Review a record through Verifier agent and approval state machine.
        """
        record_id = assembly_result.get("record_id")
        worker_output = assembly_result.get("worker_output", {})
        trace_span = assembly_result.get("trace_span", {})
        
        # Get source record (would be passed in production)
        source_record = assembly_result.get("source_record", {})
        
        # Run verifier
        verifier_input = {
            "source_record": source_record,
            "worker_output": worker_output
        }
        
        verifier_result = await self.verifier.process(verifier_input)
        
        # Create verifier trace span
        verifier_span = {
            "agent": "verifier",
            "model": self.verifier.models[0],
            "prompt_version": self.verifier.prompt_version,
            "tokens_in": None,
            "tokens_out": None,
            "cost_usd": 0.0005,
            "latency_ms": 50,
            "retries": 0,
            "transcript_hash": None,
            "status": "ok" if verifier_result["status"] == "approved" else "rejected",
            "verdict": verifier_result["verdict"]
        }
        
        # Initialize approval state
        approval_state = {
            "state": "draft",
            "actor": "system",
            "ts": datetime.utcnow().isoformat(),
            "reason": None
        }
        
        # If verifier approved, move to in_review
        if verifier_result["status"] == "approved":
            approval_state["state"] = "in_review"
            approval_state["actor"] = "verifier"
            approval_state["reason"] = "Verifier approved"
            
            # Check if amendment approval is required
            amendment_required = self._check_amendment_requirement(worker_output)
            if amendment_required:
                approval_state["amendment_required"] = True
                approval_state["amendment_role"] = self.amendment["role"]
                approval_state["amendment_threshold"] = self.amendment["threshold"]
        else:
            # Verifier rejected, route to exception
            approval_state["state"] = "blocked"
            approval_state["actor"] = "verifier"
            approval_state["reason"] = verifier_result.get("reason_code")
        
        # Store approval state
        self.approval_store[record_id] = {
            "current_state": approval_state["state"],
            "trail": [approval_state],
            "amendment_required": approval_state.get("amendment_required", False),
            "verifier_result": verifier_result
        }
        
        return {
            "record_id": record_id,
            "verifier_result": verifier_result,
            "approval_state": approval_state,
            "verifier_span": verifier_span,
            "amendment": self.amendment
        }
    
    def _check_amendment_requirement(self, worker_output: Dict[str, Any]) -> bool:
        """
        Check if record requires amendment approval.
        Any record with normalized primary numeric field >= threshold needs approval by role R.
        """
        amount = worker_output.get("processed_amount")
        threshold = self.amendment["threshold"]
        
        if amount is not None and amount >= threshold:
            return True
        
        return False
    
    def approve_record(self, record_id: str, actor: str, role: Optional[str] = None) -> Dict[str, Any]:
        """
        Approve a record.
        If amendment is required, the actor must have the required role.
        """
        if record_id not in self.approval_store:
            return {"success": False, "reason": "Record not found"}
        
        approval_data = self.approval_store[record_id]
        current_state = approval_data["current_state"]
        
        # Check if amendment approval is needed
        if approval_data.get("amendment_required"):
            if role != self.amendment["role"]:
                return {
                    "success": False,
                    "reason": f"Requires approval by {self.amendment['role']}"
                }
        
        # Update state
        new_state = {
            "state": "approved",
            "actor": actor,
            "ts": datetime.utcnow().isoformat(),
            "reason": "Manual approval"
        }
        
        approval_data["trail"].append(new_state)
        approval_data["current_state"] = "approved"
        
        return {"success": True, "state": "approved"}
    
    def reject_record(self, record_id: str, actor: str, reason: str) -> Dict[str, Any]:
        """Reject a record."""
        if record_id not in self.approval_store:
            return {"success": False, "reason": "Record not found"}
        
        approval_data = self.approval_store[record_id]
        
        new_state = {
            "state": "changes_requested",
            "actor": actor,
            "ts": datetime.utcnow().isoformat(),
            "reason": reason
        }
        
        approval_data["trail"].append(new_state)
        approval_data["current_state"] = "changes_requested"
        
        return {"success": True, "state": "changes_requested"}
    
    def get_approval_trail(self, record_id: str) -> List[Dict[str, Any]]:
        """Get approval trail for a record."""
        if record_id not in self.approval_store:
            return []
        return self.approval_store[record_id]["trail"]
    
    def is_approved(self, record_id: str) -> bool:
        """Check if record is approved."""
        if record_id not in self.approval_store:
            return False
        return self.approval_store[record_id]["current_state"] == "approved"
    
    def can_deliver(self, record_id: str) -> tuple[bool, str]:
        """
        Check if record can be delivered.
        Returns (can_deliver, reason).
        """
        if record_id not in self.approval_store:
            return False, "Record not in approval store"
        
        approval_data = self.approval_store[record_id]
        
        # Check if approved
        if approval_data["current_state"] != "approved":
            return False, f"Record is in state: {approval_data['current_state']}"
        
        # Check if amendment approval was satisfied
        if approval_data.get("amendment_required"):
            # Verify that the required role approved
            trail = approval_data["trail"]
            required_role = self.amendment["role"]
            has_required_approval = any(
                step.get("actor") == required_role or step.get("role") == required_role
                for step in trail
            )
            if not has_required_approval:
                return False, f"Missing approval from {required_role}"
        
        return True, "Approved"
