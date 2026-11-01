"""Shared data structures supporting both Member A and Member B field names."""
from typing import List, Dict, Any, Optional


class TriageDecision:
    def __init__(
        self,
        outcome: str = "rules",
        needs_clarification: bool = False,
        clarifying_question: Optional[str] = None,
        clarification_question: Optional[str] = None,
        replaces: Optional[List[str]] = None,
        explanation: str = "",
        reason: str = "",
        **kwargs,
    ):
        self.outcome = outcome
        self.needs_clarification = bool(needs_clarification)
        q = clarifying_question or clarification_question or kwargs.get("question") or ""
        self.clarifying_question = q
        self.clarification_question = q
        self.replaces = list(replaces) if replaces else []
        exp = explanation or reason or kwargs.get("message", "")
        self.explanation = exp
        self.reason = exp
        for k, v in kwargs.items():
            setattr(self, k, v)


class RuleDraft:
    def __init__(
        self,
        rules: Optional[List[Dict[str, Any]]] = None,
        replaces: Optional[List[str]] = None,
        explanation: str = "",
        reason: str = "",
        assumptions: Optional[List[str]] = None,
        error: Optional[str] = None,
        **kwargs,
    ):
        self.rules = list(rules) if rules else []
        self.replaces = list(replaces) if replaces else []
        exp = explanation or reason or kwargs.get("message", "")
        self.explanation = exp
        self.reason = exp
        self.assumptions = list(assumptions) if assumptions else []
        self.error = error
        for k, v in kwargs.items():
            setattr(self, k, v)
