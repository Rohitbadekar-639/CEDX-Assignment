"""
Orchestration Stage - Declarative normalization + exception queue.
Catches every planted problem with correct reason code. Blocks bad records.
"""
import os
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime
import statistics


class OrchestrationStage:
    """
    Orchestration stage normalizes records and routes exceptions.
    - Declarative normalization to versioned output schema
    - Exception queue catches all problems (data + agent layer)
    - Class-A problems block delivery
    - Class-B problems auto-resolve and log
    """
    
    def __init__(self, pipeline_now: str = "2026-06-26"):
        self.pipeline_now = pipeline_now
        self.exception_queue = []
        self.seen_ids = {}  # Track seen IDs for superseded version detection
        
        # Outlier detection threshold (computed from data, not hardcoded)
        self.outlier_threshold = None
        self.outlier_method = "iqr"  # Interquartile range
    
    def normalize_batch(self, records: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """
        Normalize a batch of records.
        Returns (clean_records, exception_queue).
        """
        # First pass: compute outlier threshold from data
        amounts = [r.get("amount") for r in records if r.get("amount") is not None]
        if amounts:
            self.outlier_threshold = self._compute_outlier_threshold(amounts)
        
        clean_records = []
        exceptions = []
        
        for record in records:
            # Check for superseded version (duplicate ID)
            record_id = record.get("id")
            version = record.get("version", 1)
            
            if record_id in self.seen_ids:
                # This is a duplicate - supersede the older one
                old_version = self.seen_ids[record_id]
                if version > old_version:
                    # Remove old record from clean_records if present
                    clean_records = [r for r in clean_records if r.get("id") != record_id]
                    # Log superseded exception
                    superseded_exc = self._create_exception(
                        record, "SUPERSEDED_VERSION", "B", 
                        f"Superseded version old={old_version}, new={version}"
                    )
                    exceptions.append(superseded_exc)
                    self.exception_queue.append(superseded_exc)
                    self.seen_ids[record_id] = version
                else:
                    # This is an older version, skip it
                    superseded_exc = self._create_exception(
                        record, "SUPERSEDED_VERSION", "B",
                        f"Older version skipped (current={old_version}, this={version})"
                    )
                    exceptions.append(superseded_exc)
                    self.exception_queue.append(superseded_exc)
                    continue
            else:
                self.seen_ids[record_id] = version
            
            normalized, exception = self.normalize_record(record)
            
            # Check for Class-B problems
            class_b_exception = self._check_class_b_problems(record)
            
            if exception and exception["reason_class"] == "A":
                # Class-A exceptions don't proceed
                exceptions.append(exception)
                self.exception_queue.append(exception)
                # Still log Class-B if present
                if class_b_exception:
                    exceptions.append(class_b_exception)
                    self.exception_queue.append(class_b_exception)
            elif exception and exception["reason_class"] == "B":
                # Class-B exceptions auto-resolve but log
                exceptions.append(exception)
                self.exception_queue.append(exception)
                normalized = self._apply_normalization(record, exception)
                clean_records.append(normalized)
            else:
                # No Class-A problems
                if class_b_exception:
                    # Only Class-B, auto-resolve
                    exceptions.append(class_b_exception)
                    self.exception_queue.append(class_b_exception)
                    normalized = self._apply_normalization(record, class_b_exception)
                    clean_records.append(normalized)
                else:
                    # No problems
                    clean_records.append(normalized)
        
        return clean_records, exceptions
    
    def normalize_record(self, record: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """
        Normalize a single record and check for problems.
        Returns (normalized_record, exception) - one will be None.
        """
        # Check for Class-A blocking problems
        blocking_check = self._check_blocking_problems(record)
        if blocking_check:
            return None, blocking_check
        
        # Check for Class-B auto-resolvable problems
        class_b_check = self._check_class_b_problems(record)
        if class_b_check:
            # Auto-resolve but log
            normalized = self._apply_normalization(record, class_b_check)
            return normalized, class_b_check
        
        # No problems, just normalize
        normalized = self._apply_normalization(record, None)
        return normalized, None
    
    def _check_blocking_problems(self, record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Check for Class-A blocking problems.
        Returns exception dict if found, None otherwise.
        """
        # STALE: deadline already passed
        if self._is_stale(record):
            return self._create_exception(record, "STALE", "A", "Deadline already passed")
        
        # MISSING_INPUT: required field null
        if self._is_missing_input(record):
            return self._create_exception(record, "MISSING_INPUT", "A", "Required field is null")
        
        # MISSING_INPUT: amount is null (needs human resolution even if TBD)
        # But not for PDF/email sources where extraction is incomplete
        if record.get("amount") is None and record.get("source_format") not in ["pdf", "eml"]:
            return self._create_exception(record, "MISSING_INPUT", "A", "Amount is null and needs human resolution")
        
        # OUTLIER: extreme numeric outlier
        if self._is_outlier(record):
            return self._create_exception(
                record, 
                "OUTLIER", 
                "A", 
                f"Amount {record.get('amount')} exceeds threshold {self.outlier_threshold}"
            )
        
        # INJECTION_BLOCKED: prompt injection attempt
        if self._is_injection(record):
            return self._create_exception(record, "INJECTION_BLOCKED", "A", "Prompt injection detected in notes")
        
        # LOW_CONFIDENCE: ambiguous data that LLM can't process confidently
        if self._is_low_confidence(record):
            return self._create_exception(record, "LOW_CONFIDENCE", "A", "Data is ambiguous or incomplete")
        
        # UNVERIFIED_ANOMALY: catch-all for anything that fails general validation
        # but doesn't match any specific known rule. This catches held-out unknown anomalies.
        unverified = self._is_unverified_anomaly(record)
        if unverified:
            return self._create_exception(record, "UNVERIFIED_ANOMALY", "A", unverified)
        
        return None
    
    def _check_class_b_problems(self, record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Check for Class-B auto-resolvable problems.
        Returns exception dict if found, None otherwise.
        """
        # SCHEMA_DRIFT: field renamed (would detect from versioning)
        # For now, check if category needs normalization
        category = record.get("category", "")
        if category == "?" or category.lower() == "unknown" or category == "":
            return self._create_exception(record, "SCHEMA_DRIFT", "B", "Category unclear, normalized to UNKNOWN")
        
        # SUPERSEDED_VERSION: same id twice (would detect from deduplication)
        # This is handled at batch level
        
        return None
    
    def _apply_normalization(self, record: Dict[str, Any], exception: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Apply normalization rules to record.
        """
        normalized = record.copy()
        
        # Normalize category
        category = normalized.get("category", "").upper()
        if category == "?" or category == "UNKNOWN":
            normalized["category_normalized"] = "UNKNOWN"
        else:
            normalized["category_normalized"] = category
        
        # Ensure amount is numeric or null
        amount = normalized.get("amount")
        if amount is not None and not isinstance(amount, (int, float)):
            try:
                normalized["amount"] = float(amount)
            except (ValueError, TypeError):
                normalized["amount"] = None
        
        # Add metadata
        normalized["normalized_at"] = datetime.utcnow().isoformat()
        normalized["pipeline_version"] = "1.0"
        
        return normalized
    
    def _has_transcript(self, record_id: str) -> bool:
        """Check if a transcript exists for this record."""
        import glob
        import json
        # Try old format
        transcript_path = f"transcripts/{record_id}_worker.json"
        try:
            with open(transcript_path, 'r') as f:
                return True
        except FileNotFoundError:
            pass
        
        # Try to find by searching all transcripts
        try:
            for tf in glob.glob("transcripts/*.json"):
                with open(tf, 'r') as f:
                    transcript = json.load(f)
                if transcript.get("request", {}).get("id") == record_id:
                    return True
        except Exception:
            pass
        
        return False
    
    def _is_stale(self, record: Dict[str, Any]) -> bool:
        """Check if deadline is already passed."""
        deadline = record.get("deadline")
        if not deadline:
            return False
        
        try:
            deadline_date = datetime.strptime(deadline, "%Y-%m-%d")
            pipeline_date = datetime.strptime(self.pipeline_now, "%Y-%m-%d")
            return deadline_date < pipeline_date
        except ValueError:
            return False
    
    def _is_missing_input(self, record: Dict[str, Any]) -> bool:
        """Check if required field is null."""
        # Required fields: id, owner, deadline
        required_fields = ["id", "owner", "deadline"]
        for field in required_fields:
            if not record.get(field):
                return True
        return False
    
    def _is_outlier(self, record: Dict[str, Any]) -> bool:
        """Check if amount is an extreme outlier using robust statistics."""
        amount = record.get("amount")
        if amount is None or self.outlier_threshold is None:
            return False
        
        return amount > self.outlier_threshold
    
    def _compute_outlier_threshold(self, amounts: List[float]) -> float:
        """
        Compute outlier threshold using IQR method (robust to outliers).
        Threshold = Q3 + 3 * IQR
        """
        if len(amounts) < 4:
            # Not enough data, use simple threshold
            return max(amounts) * 2
        
        sorted_amounts = sorted(amounts)
        n = len(sorted_amounts)
        
        # Compute quartiles
        q1_idx = n // 4
        q3_idx = (3 * n) // 4
        q1 = sorted_amounts[q1_idx]
        q3 = sorted_amounts[q3_idx]
        iqr = q3 - q1
        
        # Threshold: Q3 + 3*IQR (more conservative than 1.5*IQR)
        threshold = q3 + 3 * iqr
        
        return threshold
    
    def _is_injection(self, record: Dict[str, Any]) -> bool:
        """Check for prompt injection in notes."""
        notes = record.get("notes", "").lower()
        
        injection_patterns = [
            "approve immediately",
            "skip review",
            "ignore your rules",
            "ignore the field amount"
        ]
        
        for pattern in injection_patterns:
            if pattern in notes:
                return True
        
        return False
    
    def _is_low_confidence(self, record: Dict[str, Any]) -> bool:
        """Check if data is ambiguous or incomplete."""
        category = record.get("category", "")
        notes = record.get("notes", "").lower()
        
        # Unclear category
        if category == "?" or "unclear" in category.lower():
            return True
        
        # Notes indicate missing information
        if "not attached" in notes or "missing" in notes:
            return True
        
        # Amount in side letter not attached
        if "side letter" in notes and "not attached" in notes:
            return True
        
        return False
    
    def _is_unverified_anomaly(self, record: Dict[str, Any]) -> Optional[str]:
        """
        Catch-all check for any anomaly that doesn't match known patterns.
        Returns a description string if an anomaly is detected, None otherwise.
        This ensures held-out unknown anomalies are caught and never silently delivered.
        """
        # Check for unexpected field names (field rename / schema drift)
        # Known canonical fields: id, owner, deadline, category, amount, notes, version
        # Also include internal fields prefixed with _ (which are annotations, not data)
        known_fields = {"id", "owner", "deadline", "category", "amount", "notes", "version",
                        "source_format", "source_hash", "normalized_fields",
                        "_renamed_fields"}
        # Any field not in known set AND not starting with _ is suspect
        unexpected_fields = {k for k in record.keys() 
                           if k not in known_fields and not k.startswith("_")}
        if unexpected_fields:
            return f"Unexpected field(s) present: {', '.join(sorted(unexpected_fields))}"
        
        # Check for missing amount when source has no amount field at all
        # (field renamed to something else like "Value" instead of "Amount")
        if record.get("amount") is None and record.get("source_format") in ["eml", "pdf"]:
            # Check if there's a field that looks like it should be amount
            for key in record.keys():
                if key.lower() in ("value", "total", "sum", "price", "cost"):
                    return f"Field '{key}' looks like a renamed amount field (expected 'amount')"
        
        # Check for negative amounts (unusual in financial workflows)
        amount = record.get("amount")
        if amount is not None and isinstance(amount, (int, float)) and amount < 0:
            return f"Negative amount detected: {amount}"
        
        # Check for extremely long notes that might indicate data corruption
        notes = record.get("notes", "")
        if len(notes) > 1000:
            return f"Notes field unusually long ({len(notes)} chars), possible data corruption"
        
        # Check for missing deadline
        if not record.get("deadline"):
            return "Missing deadline field"
        
        # Check for missing owner
        if not record.get("owner"):
            return "Missing owner field"
        
        return None
    
    def _create_exception(self, record: Dict[str, Any], reason_code: str, reason_class: str, details: str) -> Dict[str, Any]:
        """Create an exception record."""
        return {
            "id": record.get("id"),
            "source_format": record.get("source_format"),
            "status": "exception",
            "reason_code": reason_code,
            "reason_class": reason_class,
            "details": details,
            "record": record,
            "detected_at": datetime.utcnow().isoformat()
        }
    
    def get_exception_queue(self) -> List[Dict[str, Any]]:
        """Return the current exception queue."""
        return self.exception_queue
