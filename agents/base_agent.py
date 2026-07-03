"""
Base agent contract for CEDX multi-agent fleet.
All agents must inherit from this and implement the required methods.
"""
from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json


@dataclass
class AgentSpan:
    """Single span in an agent trace."""
    agent: str
    model: Optional[str]
    prompt_version: Optional[str]
    tokens_in: Optional[int]
    tokens_out: Optional[int]
    cost_usd: Optional[float]
    latency_ms: Optional[float]
    retries: int
    transcript_hash: Optional[str]
    status: str  # ok, retried, rejected, overruled, routed, abstained, killed
    verdict: Optional[str] = None  # For verifier: pass | fail | needs_human


class BaseAgent(ABC):
    """
    Base class for all agents in the fleet.
    Enforces typed contracts and traceability.
    """
    
    def __init__(self, name: str, role: str, models: List[str], can_call: List[str]):
        self.name = name
        self.role = role
        self.models = models
        self.can_call = can_call
        self.prompt_version = "1.0"
    
    @abstractmethod
    def get_input_schema(self) -> Dict[str, Any]:
        """Return the JSON schema for this agent's input."""
        pass
    
    @abstractmethod
    def get_output_schema(self) -> Dict[str, Any]:
        """Return the JSON schema for this agent's output."""
        pass
    
    @abstractmethod
    async def process(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Process input data and return output.
        Must return a dict conforming to get_output_schema().
        """
        pass
    
    def create_span(self, status: str, **kwargs) -> AgentSpan:
        """Create an agent trace span."""
        return AgentSpan(
            agent=self.name,
            model=kwargs.get('model'),
            prompt_version=self.prompt_version,
            tokens_in=kwargs.get('tokens_in'),
            tokens_out=kwargs.get('tokens_out'),
            cost_usd=kwargs.get('cost_usd'),
            latency_ms=kwargs.get('latency_ms'),
            retries=kwargs.get('retries', 0),
            transcript_hash=kwargs.get('transcript_hash'),
            status=status,
            verdict=kwargs.get('verdict')
        )
    
    def validate_input(self, input_data: Dict[str, Any]) -> bool:
        """Validate input against schema."""
        # Basic validation - can be enhanced with jsonschema
        return isinstance(input_data, dict)
    
    def validate_output(self, output_data: Dict[str, Any]) -> bool:
        """Validate output against schema."""
        # Basic validation - can be enhanced with jsonschema
        return isinstance(output_data, dict)
    
    def to_dict(self) -> Dict[str, Any]:
        """Serialize agent definition for audit."""
        return {
            "name": self.name,
            "role": self.role,
            "models": self.models,
            "prompt_version": self.prompt_version,
            "can_call": self.can_call
        }
