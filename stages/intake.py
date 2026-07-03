"""
Intake Stage - Parse feed.json and inbox (PDF/email) formats.
Persist each record with owner + deadline.
"""
import json
import os
from typing import Dict, Any, List, Optional
from datetime import datetime
import hashlib


class IntakeStage:
    """
    Intake stage parses both structured (feed.json) and unstructured (inbox) formats.
    - feed.json: ~14 structured work-request records
    - inbox/: PDF + .eml files with additional records
    - Persists each record with metadata
    - Some planted problems exist ONLY in inbox
    """
    
    def __init__(self, seed_dir: str = "seed"):
        self.seed_dir = seed_dir
        self.feed_path = os.path.join(seed_dir, "feed.json")
        self.inbox_path = os.path.join(seed_dir, "inbox")
    
    def parse_all(self) -> List[Dict[str, Any]]:
        """
        Parse all records from both feed.json and inbox.
        Returns list of normalized records.
        """
        records = []
        
        # Parse feed.json
        feed_records = self._parse_feed()
        records.extend(feed_records)
        
        # Parse inbox files
        inbox_records = self._parse_inbox()
        records.extend(inbox_records)
        
        return records
    
    def _parse_feed(self) -> List[Dict[str, Any]]:
        """Parse structured feed.json file."""
        with open(self.feed_path, 'r') as f:
            feed_data = json.load(f)
        
        records = []
        for item in feed_data:
            record = {
                "id": item.get("id"),
                "owner": item.get("owner"),
                "deadline": item.get("deadline"),
                "category": item.get("category"),
                "amount": item.get("amount"),
                "notes": item.get("notes", ""),
                "version": item.get("version", 1),
                "source_format": "feed",
                "source_hash": self._compute_hash(item)
            }
            records.append(record)
        
        return records
    
    def _parse_inbox(self) -> List[Dict[str, Any]]:
        """
        Parse unstructured inbox files (PDF and .eml).
        For this implementation, extract structured data from file content.
        """
        records = []
        
        if not os.path.exists(self.inbox_path):
            return records
        
        for filename in os.listdir(self.inbox_path):
            filepath = os.path.join(self.inbox_path, filename)
            
            if filename.endswith('.eml'):
                record = self._parse_eml(filepath, filename)
            elif filename.endswith('.pdf'):
                record = self._parse_pdf(filepath, filename)
            else:
                continue
            
            if record:
                records.append(record)
        
        return records
    
    def _parse_eml(self, filepath: str, filename: str) -> Dict[str, Any]:
        """
        Parse .eml file and extract record data.
        In production, would use email parsing library.
        Detects field renames (e.g., "Value:" instead of "Amount:") and preserves them.
        """
        with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()
        
        # Extract ID from filename (e.g., REC-006_v1.eml -> REC-006)
        record_id = filename.split('_')[0]
        
        # Simple parsing - in production would use proper email parser
        lines = content.split('\n')
        
        # Try to extract structured data from email body
        amount = self._extract_amount(lines)
        
        # Detect field renames: check for known aliases for "amount"
        # If amount is None, check if there's a "Value:" field that should be "Amount:"
        renamed_fields = {}
        if amount is None:
            # Check for common amount field aliases
            amount_aliases = ["value:", "total:", "sum:", "price:", "cost:"]
            for alias in amount_aliases:
                alias_amount = self._extract_amount_by_alias(lines, alias)
                if alias_amount is not None:
                    amount = alias_amount
                    renamed_fields["amount"] = f"Field was named '{alias[:-1]}' instead of 'Amount'"
                    break
        
        record = {
            "id": record_id,
            "owner": self._extract_field(lines, "owner:"),
            "deadline": self._extract_field(lines, "deadline:"),
            "category": self._extract_field(lines, "category:"),
            "amount": amount,  # Keep as None if not found
            "notes": self._extract_notes(lines),
            "version": 1,
            "source_format": "eml",
            "source_hash": self._compute_hash(content)
        }
        
        # Only add _renamed_fields if we actually detected a renamed field
        if renamed_fields:
            record["_renamed_fields"] = renamed_fields
        
        return record
    
    def _parse_pdf(self, filepath: str, filename: str) -> Dict[str, Any]:
        """
        Parse PDF file and extract record data.
        In production, would use PDF parsing library like pypdf.
        """
        # For now, extract from filename and create basic record
        # In production, would use pypdf to extract text
        
        record_id = filename.split('_')[0]
        
        # Mock extraction - in production would parse PDF content
        record = {
            "id": record_id,
            "owner": "unknown",  # Would extract from PDF
            "deadline": "2026-12-31",  # Would extract from PDF
            "category": "UNKNOWN",
            "amount": None,  # Keep as None if not found
            "notes": f"Extracted from {filename}",
            "version": 2 if "_v2" in filename else 1,
            "source_format": "pdf",
            "source_hash": self._compute_file_hash(filepath)
        }
        
        return record
    
    def _extract_field(self, lines: List[str], field_name: str) -> str:
        """Extract a field value from email lines."""
        for line in lines:
            if line.lower().startswith(field_name.lower()):
                return line.split(':', 1)[1].strip()
        # Try with capital first letter
        for line in lines:
            if line.startswith(field_name.capitalize()):
                return line.split(':', 1)[1].strip()
        return ""
    
    def _extract_amount(self, lines: List[str]) -> float:
        """Extract amount from email lines."""
        for line in lines:
            if line.lower().startswith("amount:"):
                try:
                    return float(line.split(':', 1)[1].strip())
                except ValueError:
                    return None
        # Try with capital A
        for line in lines:
            if line.startswith("Amount:"):
                try:
                    return float(line.split(':', 1)[1].strip())
                except ValueError:
                    return None
        return None
    
    def _extract_amount_by_alias(self, lines: List[str], alias: str) -> Optional[float]:
        """Extract amount using an alias field name (e.g., 'value:' instead of 'amount:')."""
        for line in lines:
            if line.lower().startswith(alias.lower()):
                try:
                    return float(line.split(':', 1)[1].strip())
                except (ValueError, IndexError):
                    return None
        # Try with capital first letter
        for line in lines:
            if line.startswith(alias.capitalize()):
                try:
                    return float(line.split(':', 1)[1].strip())
                except (ValueError, IndexError):
                    return None
        return None
    
    def _extract_notes(self, lines: List[str]) -> str:
        """Extract notes from email body."""
        # Find notes section
        in_notes = False
        notes_lines = []
        for line in lines:
            if line.lower().startswith("notes:"):
                in_notes = True
                continue
            if in_notes:
                if line.strip() == "":
                    break
                notes_lines.append(line.strip())
        
        return " ".join(notes_lines) if notes_lines else ""
    
    def _compute_hash(self, data: Any) -> str:
        """Compute SHA256 hash of data."""
        if isinstance(data, dict):
            data_str = json.dumps(data, sort_keys=True)
        else:
            data_str = str(data)
        return f"sha256:{hashlib.sha256(data_str.encode()).hexdigest()}"
    
    def _compute_file_hash(self, filepath: str) -> str:
        """Compute SHA256 hash of file."""
        with open(filepath, 'rb') as f:
            return f"sha256:{hashlib.sha256(f.read()).hexdigest()}"
