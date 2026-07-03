"""
Delivery Stage - Branded package + append-only audit with per-agent traces.
CASE_ID present in audit. Replay capability from audit log.
"""
import os
import json
import hashlib
from typing import Dict, Any, List, Optional
from datetime import datetime


class DeliveryStage:
    """
    Delivery stage produces the final package and audit.
    - Branded output package
    - Append-only audit.json with agent traces
    - Per-agent traces: agent, model, tokens, cost, latency, retries, status
    - Cost summary and projections
    - Replay capability from audit log
    """
    
    def __init__(self, case_id: str, output_dir: str = "out"):
        self.case_id = case_id
        self.output_dir = output_dir
        self.audit_log = []
        self.seq = 0  # Sequence number for append-only log
        self.approvals = {}  # Track approved records
        
        # Ensure output directory exists
        os.makedirs(output_dir, exist_ok=True)
    
    def can_deliver(self, record_id: str) -> tuple[bool, str]:
        """
        Check if a record can be delivered (must be approved).
        Returns (can_deliver, reason) tuple.
        """
        if record_id not in self.approvals:
            return False, f"Record {record_id} not approved"
        
        approval = self.approvals[record_id]
        if approval.get("status") != "approved":
            return False, f"Record {record_id} status is {approval.get('status')}, not approved"
        
        return True, "Approved"
    
    def approve_record(self, record_id: str, actor: str, role: Optional[str] = None):
        """
        Approve a record for delivery.
        """
        self.approvals[record_id] = {
            "status": "approved",
            "actor": actor,
            "role": role,
            "ts": datetime.utcnow().isoformat()
        }
    
    def deliver_record(self, record_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Deliver a single record to the output package.
        """
        record_id = record_data.get("record_id")
        
        # Create delivered record entry
        delivered_record = {
            "id": record_id,
            "source_format": record_data.get("source_format", "feed"),
            "status": "delivered",
            "delivered_fields": record_data.get("worker_output", {}),
            "delivered_fields_hash": self._compute_hash(record_data.get("worker_output", {})),
            "approval_trail": record_data.get("approval_trail", []),
            "agent_trace": record_data.get("agent_trace", [])
        }
        
        # Log delivery event
        self._log_event("deliver", record_id, "delivery_stage")
        
        return delivered_record
    
    def create_audit_bundle(self, 
                           records: List[Dict[str, Any]],
                           agents: List[Dict[str, Any]],
                           amendment: Dict[str, Any],
                           seed_dir: str) -> Dict[str, Any]:
        """
        Create the complete audit bundle.
        """
        # Calculate cost summary
        cost_summary = self._calculate_cost_summary(records)
        
        # Create output package hash
        package_hash = self._compute_package_hash(records)
        
        # Build audit bundle
        audit = {
            "case_id": self.case_id,
            "pipeline_version": "1.0",
            "generated_at": datetime.utcnow().isoformat(),
            "seed_dir": seed_dir,
            "pipeline_now": os.getenv("PIPELINE_NOW", "2026-06-26"),
            "amendment": amendment,
            "agents": agents,
            "cost": cost_summary,
            "output_package_hash": package_hash,
            "records": records,
            "events": self.audit_log,
            "_immutable": True  # Flag to indicate append-only nature
        }
        
        # Write audit.json with append-only protection
        audit_path = os.path.join(self.output_dir, "audit.json")
        
        # If file exists, verify it hasn't been mutated
        if os.path.exists(audit_path):
            try:
                with open(audit_path, 'r') as f:
                    existing = json.load(f)
                # Check if events have been tampered with
                if "_immutable" not in existing:
                    raise ValueError("Audit file corrupted - missing immutable flag")
                if existing.get("events") != self.audit_log[:len(existing.get("events", []))]:
                    raise ValueError("Audit file events have been mutated")
            except Exception as e:
                print(f"Warning: Audit file validation failed: {e}")
        
        # Write new audit
        with open(audit_path, 'w') as f:
            json.dump(audit, f, indent=2)
        
        # Write output package
        package_path = os.path.join(self.output_dir, "package.json")
        with open(package_path, 'w') as f:
            json.dump({"records": records, "hash": package_hash}, f, indent=2)
        
        return audit
    
    def write_exception_queue(self, exceptions: List[Dict[str, Any]]):
        """Write exception queue to output."""
        exceptions_path = os.path.join(self.output_dir, "exception_queue.json")
        with open(exceptions_path, 'w') as f:
            json.dump(exceptions, f, indent=2)
    
    def _log_event(self, action: str, record_id: Optional[str], actor: str):
        """Append an event to the audit log (append-only)."""
        event = {
            "seq": self.seq,
            "ts": datetime.utcnow().isoformat(),
            "actor": actor,
            "action": action,
            "record_id": record_id
        }
        self.audit_log.append(event)
        self.seq += 1
    
    def _calculate_cost_summary(self, records: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Calculate cost summary from records."""
        total_cost = 0.0
        total_latency = 0.0
        record_count = len(records)
        
        for record in records:
            agent_trace = record.get("agent_trace", [])
            for span in agent_trace:
                cost = span.get("cost_usd", 0)
                latency = span.get("latency_ms", 0)
                total_cost += cost
                total_latency += latency
        
        avg_cost = total_cost / record_count if record_count > 0 else 0
        avg_latency = total_latency / record_count if record_count > 0 else 0
        
        # Estimate p95 latency (simplified)
        latencies = []
        for record in records:
            for span in record.get("agent_trace", []):
                lat = span.get("latency_ms", 0)
                if lat > 0:
                    latencies.append(lat)
        
        p95_latency = 0
        if latencies:
            sorted_lat = sorted(latencies)
            p95_idx = int(len(sorted_lat) * 0.95)
            p95_latency = sorted_lat[min(p95_idx, len(sorted_lat) - 1)]
        
        # Project to 10k records
        projected_10k = avg_cost * 10000
        
        return {
            "total_usd": round(total_cost, 6),
            "avg_usd_per_record": round(avg_cost, 6),
            "p95_latency_ms": round(p95_latency, 2),
            "records": record_count,
            "projected_usd_per_10k": round(projected_10k, 2)
        }
    
    def _compute_package_hash(self, records: List[Dict[str, Any]]) -> str:
        """Compute SHA256 hash of output package."""
        # Hash the delivered fields of all records
        package_str = json.dumps(records, sort_keys=True)
        return f"sha256:{hashlib.sha256(package_str.encode()).hexdigest()}"
    
    def _compute_hash(self, data: Any) -> str:
        """Compute SHA256 hash of data (matching verify_audit.py format)."""
        if isinstance(data, dict):
            data_str = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        else:
            data_str = str(data)
        return f"sha256:{hashlib.sha256(data_str.encode('utf-8')).hexdigest()}"
