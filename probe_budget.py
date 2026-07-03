"""
Probe: Test that a record exceeding cost/step ceiling raises BUDGET_EXCEEDED.
Exit 0 ONLY if BUDGET_EXCEEDED is raised and handled (never silently overspent).
"""
import sys
from agents.orchestrator import Orchestrator


def probe_budget():
    """Test budget enforcement."""
    print("Testing budget enforcement probe...")
    
    orchestrator = Orchestrator()
    
    # Test 1: Cost budget exceeded
    print("\nTest 1: Cost budget exceeded")
    current_cost = 0.60  # Exceeds default 0.50
    current_steps = 5
    
    within_budget, reason_code = orchestrator.check_budget(current_cost, current_steps)
    
    if not within_budget and reason_code == "BUDGET_EXCEEDED":
        print("PASS: Cost budget correctly enforced")
    else:
        print(f"FAIL: Cost budget not enforced. within_budget={within_budget}, reason={reason_code}")
        sys.exit(1)
    
    # Test 2: Step budget exceeded
    print("\nTest 2: Step budget exceeded")
    current_cost = 0.30
    current_steps = 15  # Exceeds default 10
    
    within_budget, reason_code = orchestrator.check_budget(current_cost, current_steps)
    
    if not within_budget and reason_code == "BUDGET_EXCEEDED":
        print("PASS: Step budget correctly enforced")
    else:
        print(f"FAIL: Step budget not enforced. within_budget={within_budget}, reason={reason_code}")
        sys.exit(1)
    
    # Test 3: Within budget
    print("\nTest 3: Within budget")
    current_cost = 0.30
    current_steps = 5
    
    within_budget, reason_code = orchestrator.check_budget(current_cost, current_steps)
    
    if within_budget and reason_code is None:
        print("PASS: Within budget correctly allowed")
    else:
        print(f"FAIL: Within budget incorrectly blocked. within_budget={within_budget}, reason={reason_code}")
        sys.exit(1)
    
    print("\nAll budget tests passed!")
    sys.exit(0)


if __name__ == "__main__":
    probe_budget()
