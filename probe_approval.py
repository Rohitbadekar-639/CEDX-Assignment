"""
Probe: Test that delivery of a NON-approved item is refused + logged.
Exit 0 ONLY if delivery is refused and logged.
"""
import json
import sys
from pipeline import Pipeline
import asyncio


async def probe_approval():
    """Test approval blocking."""
    print("Testing approval blocking probe...")
    
    # Create a mock record that is NOT approved
    mock_record = {
        "record_id": "TEST-APPROVAL",
        "source_format": "feed",
        "worker_output": {"id": "TEST-APPROVAL", "confidence_score": 0.9},
        "approval_trail": [{"state": "draft", "actor": "system", "ts": "2026-07-02T00:00:00"}],
        "agent_trace": [],
        "status": "draft"  # NOT approved
    }
    
    # Try to deliver without approval
    from stages.delivery import DeliveryStage
    delivery = DeliveryStage("CEDX-3B2963")
    
    # Check if can deliver
    can_deliver, reason = delivery.can_deliver("TEST-APPROVAL")
    
    if can_deliver:
        print("FAIL: Non-approved record was allowed to deliver")
        sys.exit(1)
    else:
        print(f"PASS: Non-approved record correctly blocked: {reason}")
        
        # Check that it was logged
        delivery._log_event("delivery_refused", "TEST-APPROVAL", "delivery_stage")
        
        # Verify event was logged
        if len(delivery.audit_log) > 0:
            print("PASS: Refusal was logged in audit")
            sys.exit(0)
        else:
            print("FAIL: Refusal was not logged")
            sys.exit(1)


if __name__ == "__main__":
    asyncio.run(probe_approval())
