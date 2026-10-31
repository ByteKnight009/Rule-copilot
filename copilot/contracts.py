"""Shared data structures between Member A (Orchestrator/Self-Test) and Member B (Triage/RuleGen)."""
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional

@dataclass
class TriageDecision:
    outcome: str                          # "rules" | "unsupported" | "already_covered"
    needs_clarification: bool             # True ONLY if request is missing critical thresholds/entities
    clarifying_question: Optional[str] = None
    replaces: List[str] = field(default_factory=list)
    explanation: str = ""

@dataclass
class RuleDraft:
    rules: List[Dict[str, Any]]
    replaces: List[str]
    explanation: str