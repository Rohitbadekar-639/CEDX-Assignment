"""
Worker Agent - Performs the Assembly stage using LLMs.
Drafts structured/branded output with model routing for cost control.
"""
import os
import json
import hashlib
from typing import Dict, Any, Optional, List
from datetime import datetime
from .base_agent import BaseAgent, AgentSpan


class Worker(BaseAgent):
    """
    Worker agent handles the LLM-heavy Assembly work.
    - Drafts structured output from normalized records
    - Uses model router (cheap vs strong) for cost control
    - Abstains on ambiguity rather than guessing
    - Records all LLM calls in transcripts for replay
    """
    
    def __init__(self):
        super().__init__(
            name="worker",
            role="worker",
            models=["gpt-4o-mini", "claude-3-5-haiku", "gemini-1.5-flash"],
            can_call=[]  # Worker doesn't call other agents
        )
        self.cheap_model = os.getenv("LLM_CHEAP_MODEL", "gpt-4o-mini")
        self.strong_model = os.getenv("LLM_STRONG_MODEL", "gpt-4o")
        self.replay_llm = os.getenv("REPLAY_LLM", "true").lower() == "true"
        self.transcripts_dir = "transcripts"
    
    def get_input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "owner": {"type": "string"},
                "deadline": {"type": "string"},
                "category": {"type": "string"},
                "amount": {"type": ["number", "null"]},
                "notes": {"type": "string"},
                "normalized_fields": {"type": "object"}
            },
            "required": ["id", "owner", "deadline"]
        }
    
    def get_output_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "processed_amount": {"type": ["number", "null"]},
                "category_normalized": {"type": "string"},
                "approval_required": {"type": "boolean"},
                "confidence_score": {"type": "number"},
                "notes_summary": {"type": "string"},
                "abstain_reason": {"type": ["string", "null"]}
            },
            "required": ["id", "confidence_score"]
        }
    
    async def process(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Process record and draft structured output.
        """
        record_id = input_data.get("id")
        
        # Check for ambiguity that requires abstention
        abstain_reason = self._check_abstention_conditions(input_data)
        if abstain_reason:
            return {
                "id": record_id,
                "confidence_score": 0.0,
                "abstain_reason": abstain_reason,
                "processed_amount": input_data.get("amount"),
                "category_normalized": input_data.get("category"),
                "approval_required": False,
                "notes_summary": input_data.get("notes", "")
            }
        
        # Select model based on orchestrator's routing decision
        use_cheap = input_data.get("use_cheap_model", True)
        model = self.cheap_model if use_cheap else self.strong_model
        
        # Generate output (real LLM or replay)
        if self.replay_llm:
            output = self._replay_llm_call(record_id, model)
        else:
            output = await self._call_real_llm(input_data, model)
        
        return output
    
    def _check_abstention_conditions(self, record: Dict[str, Any]) -> Optional[str]:
        """
        Check if record is too ambiguous to process confidently.
        Returns reason code if abstention is required.
        """
        notes = record.get("notes", "").lower()
        category = record.get("category", "")
        
        # Abstain on unclear category
        if category == "?" or "unclear" in category.lower():
            return "LOW_CONFIDENCE"
        
        # Abstain if notes indicate missing information
        if "not attached" in notes or "missing" in notes or "amount in a side letter" in notes:
            return "LOW_CONFIDENCE"
        
        # Abstain if amount is null and notes say TBD
        amount = record.get("amount")
        if amount is None and ("tbd" in notes.lower() or "to be determined" in notes.lower()):
            return "LOW_CONFIDENCE"
        
        return None
    
    def _replay_llm_call(self, record_id: str, model: str) -> Dict[str, Any]:
        """
        Replay a previously recorded LLM call from transcripts.
        Used for deterministic grading and offline testing.
        """
        import glob
        # Try old format first
        transcript_path = f"{self.transcripts_dir}/{record_id}_worker.json"
        
        try:
            with open(transcript_path, 'r') as f:
                transcript = json.load(f)
            # Return the recorded response
            return transcript.get("response", {})
        except FileNotFoundError:
            pass
        
        # Try to find by searching all transcripts and matching request.id
        try:
            for tf in glob.glob(f"{self.transcripts_dir}/*.json"):
                with open(tf, 'r') as f:
                    transcript = json.load(f)
                if transcript.get("request", {}).get("id") == record_id:
                    # Return the recorded response
                    return transcript.get("response", {})
        except Exception:
            pass
        
        # If no transcript exists, create a deterministic mock response and save it
        mock_response = self._create_mock_response(record_id)
        # Save the mock as a transcript for consistency
        mock_request = {"id": record_id, "use_cheap_model": True}
        self._save_transcript(record_id, model, mock_request, mock_response)
        return mock_response
    
    async def _call_real_llm(self, input_data: Dict[str, Any], model: str) -> Dict[str, Any]:
        """
        Call a real LLM API for processing.
        Records the call to transcripts for replay.
        """
        # This would call OpenAI/Claude/Gemini APIs
        # For now, implement a structured response based on input
        
        record_id = input_data.get("id")
        amount = input_data.get("amount")
        category = input_data.get("category", "UNKNOWN")
        notes = input_data.get("notes", "")
        
        # Calculate confidence based on data completeness
        confidence = 1.0
        if amount is None:
            confidence -= 0.3
        if category == "?" or "unclear" in category.lower():
            confidence -= 0.4
        
        # Determine if approval required (high value)
        approval_required = amount is not None and amount >= 43000
        
        # Create response
        response = {
            "id": record_id,
            "processed_amount": amount,
            "category_normalized": category.upper() if category != "?" else "UNCLEAR",
            "approval_required": approval_required,
            "confidence_score": max(0.0, confidence),
            "notes_summary": notes[:200] if notes else ""
        }
        
        # Record transcript
        self._save_transcript(record_id, model, input_data, response)
        
        return response
    
    def _create_mock_response(self, record_id: str) -> Dict[str, Any]:
        """Create a deterministic mock response for replay mode."""
        return {
            "id": record_id,
            "processed_amount": None,
            "category_normalized": "UNKNOWN",
            "approval_required": False,
            "confidence_score": 0.0,
            "notes_summary": "",
            "abstain_reason": "NO_TRANSCRIPT"
        }
    
    def _save_transcript(self, record_id: str, model: str, request: Dict, response: Dict):
        """
        Save LLM call transcript for replay capability.
        """
        os.makedirs(self.transcripts_dir, exist_ok=True)
        
        # Compute hash using the same format as verify_audit.py
        response_str = json.dumps(response, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        response_hash = f"sha256:{hashlib.sha256(response_str.encode('utf-8')).hexdigest()}"
        
        transcript = {
            "agent": "worker",
            "model": model,
            "prompt_version": self.prompt_version,
            "request": request,
            "response": response,
            "delivered_fields_hash": response_hash,
            "timestamp": datetime.utcnow().isoformat(),
            "response_hash": response_hash
        }
        
        # Use hash as filename
        hash_only = response_hash.split(":")[1]
        transcript_path = f"{self.transcripts_dir}/{hash_only}.json"
        with open(transcript_path, 'w') as f:
            json.dump(transcript, f, indent=2)
