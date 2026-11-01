"""Unit tests for copilot.triage with FakeLLM.

Tests the deterministic behavior and safety fallbacks of analyze_request.
"""

from copilot.triage import analyze_request


class FakeLLM:
    """Mock LLM matching the expected interface."""

    def __init__(self, responses: list[str] | str):
        if isinstance(responses, str):
            self.responses = [responses]
        else:
            self.responses = list(responses)
        self.calls: list[dict] = []

    def call(self, prompt: str, *, system: str = "", json_mode: bool = False) -> str:
        self.calls.append({"prompt": prompt, "system": system, "json_mode": json_mode})
        if not self.responses:
            raise RuntimeError("No more fake responses configured")
        return self.responses.pop(0)


SAMPLE_PROMPT_CTX = """
Template: Kestrel Standard Quote
Rules:
1. RestrictHardwareSection
2. AddServerInstall
3. SyncServerInstallQty
4. ServersWithoutBackup
5. ManagerApprovalDiscount
"""


def test_valid_rules_decision_returned_as_is():
    llm = FakeLLM("""{
        "outcome": "rules",
        "replaces": [],
        "needs_clarification": false,
        "clarification_question": "",
        "reason": "Standard validation rule"
    }""")
    decision = analyze_request("R01", "Block missing array", SAMPLE_PROMPT_CTX, llm)
    assert decision.outcome == "rules"
    assert decision.replaces == []
    assert decision.needs_clarification is False
    assert decision.clarification_question == ""
    assert decision.reason == "Standard validation rule"
    assert len(llm.calls) == 1


def test_unsupported_forces_replaces_empty_and_no_clarification():
    llm = FakeLLM("""{
        "outcome": "unsupported",
        "replaces": ["AddServerInstall"],
        "needs_clarification": true,
        "clarification_question": "Which email server should we use?",
        "reason": "Rules cannot send emails."
    }""")
    decision = analyze_request("R19", "Email a PDF", SAMPLE_PROMPT_CTX, llm)
    assert decision.outcome == "unsupported"
    assert decision.replaces == []
    assert decision.needs_clarification is False
    assert decision.clarification_question == ""
    assert "Rules cannot send emails" in decision.reason


def test_already_covered_forces_replaces_empty_and_no_clarification():
    llm = FakeLLM("""{
        "outcome": "already_covered",
        "replaces": ["AddServerInstall"],
        "needs_clarification": true,
        "clarification_question": "Are you sure?",
        "reason": "AddServerInstall already does this."
    }""")
    decision = analyze_request("R25", "Make sure installation is added", SAMPLE_PROMPT_CTX, llm)
    assert decision.outcome == "already_covered"
    assert decision.replaces == []
    assert decision.needs_clarification is False
    assert decision.clarification_question == ""


def test_hallucinated_replaces_id_dropped():
    llm = FakeLLM("""{
        "outcome": "rules",
        "replaces": ["ManagerApprovalDiscount", "NonExistentRuleXYZ"],
        "needs_clarification": false,
        "clarification_question": "",
        "reason": "Update approval threshold"
    }""")
    decision = analyze_request("R21", "Raise threshold to 20%", SAMPLE_PROMPT_CTX, llm)
    assert decision.outcome == "rules"
    assert decision.replaces == ["ManagerApprovalDiscount"]


def test_markdown_fenced_json_parsed():
    llm = FakeLLM("""```json
    {
        "outcome": "rules",
        "replaces": [],
        "needs_clarification": false,
        "clarification_question": "",
        "reason": "Fenced JSON response"
    }
    ```""")
    decision = analyze_request("R02", "Warn without survey", SAMPLE_PROMPT_CTX, llm)
    assert decision.outcome == "rules"
    assert decision.reason == "Fenced JSON response"


def test_invalid_json_twice_safe_fallback():
    llm = FakeLLM(["I cannot respond in JSON", "{not valid json at all"])
    decision = analyze_request("R03", "Mutual exclusion", SAMPLE_PROMPT_CTX, llm)
    assert decision.outcome == "rules"
    assert decision.replaces == []
    assert decision.needs_clarification is False
    assert len(llm.calls) == 2


def test_invalid_outcome_defaults_to_rules():
    llm = FakeLLM("""{
        "outcome": "invalid_outcome_code",
        "replaces": [],
        "needs_clarification": false,
        "clarification_question": "",
        "reason": "Something weird"
    }""")
    decision = analyze_request("R04", "Test invalid outcome", SAMPLE_PROMPT_CTX, llm)
    assert decision.outcome == "rules"


def test_needs_clarification_true_with_empty_question_becomes_false():
    llm = FakeLLM("""{
        "outcome": "rules",
        "replaces": [],
        "needs_clarification": true,
        "clarification_question": "   ",
        "reason": "Ambiguous but question was blank"
    }""")
    decision = analyze_request("R15", "Big deals", SAMPLE_PROMPT_CTX, llm)
    assert decision.outcome == "rules"
    assert decision.needs_clarification is False
    assert decision.clarification_question == ""
