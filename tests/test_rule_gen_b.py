"""Unit tests for copilot.rule_gen (Member B)."""

import json
import pytest
from copilot.rule_gen import (
    apply_hard_fixes,
    build_prompt,
    generate_or_repair_rules,
    parse_response,
    RuleDraft,
)


class FakeLLM:
    """Mock LLM matching the copilot.llm interface."""

    def __init__(self, responses: list[str] | str):
        if isinstance(responses, str):
            self._responses = [responses]
        else:
            self._responses = list(responses)
        self.call_count = 0
        self.calls: list[dict] = []

    def call(self, prompt: str, *, system: str = "", json_mode: bool = False) -> str:
        self.calls.append({"prompt": prompt, "system": system, "json_mode": json_mode})
        if self.call_count < len(self._responses):
            resp = self._responses[self.call_count]
        else:
            resp = self._responses[-1] if self._responses else ""
        self.call_count += 1
        return resp


# ---------------------------------------------------------------------------
# Required Tests
# ---------------------------------------------------------------------------

def test_generation_returns_parsed_rule_draft():
    """Generation returns a properly parsed RuleDraft dataclass."""
    response_json = json.dumps({
        "rules": [
            {
                "name": "BlockInvalidStorage",
                "explanation": "Blocks quotes when expansion shelves exist without an array.",
                "scope": "Configuration",
                "triggerType": "validate",
                "triggerCondition": "PROD_QTY('ARC-S200-EXP', 'hardware') > 0",
                "triggerParams": {},
                "triggerOrder": 100,
                "triggerStop": False,
                "actionType": "error",
                "actionParams": {"message": "S200 array required"}
            }
        ],
        "replaces": [],
        "explanation": "Blocks quotes with expansion shelves but no S200 array.",
        "assumptions": []
    })
    llm = FakeLLM(response_json)
    draft = generate_or_repair_rules(
        request_text="Block expansion shelves without array",
        clarifications=[],
        replaces=[],
        prompt_ctx="Context with products",
        llm=llm,
    )
    assert isinstance(draft, RuleDraft)
    assert len(draft.rules) == 1
    rule = draft.rules[0]
    assert rule["name"] == "BlockInvalidStorage"
    assert rule["sourceType"] == "Quote"
    assert rule["sourceName"] == "Kestrel Standard Quote"
    assert rule["triggerType"] == "validate"
    assert rule["actionType"] == "error"
    assert draft.explanation == "Blocks quotes with expansion shelves but no S200 array."


def test_update_price_trigger_params_forced_even_if_llm_wrong():
    """updatePrice triggerParams forced to {'stage': 'lineItemSubtotal'} even if LLM is wrong."""
    response_json = json.dumps({
        "rules": [
            {
                "name": "TransceiverDiscount",
                "explanation": "Takes 5% off transceivers when 50 or more.",
                "scope": "Configuration",  # Wrong scope from LLM
                "triggerType": "validate",  # Wrong triggerType from LLM
                "triggerCondition": "CAT_QTY('Hardware/Accessories/Transceivers', 'hardware') >= 50",
                "triggerParams": {"invalid": "params"},  # Wrong triggerParams
                "triggerOrder": 10,
                "triggerStop": False,
                "actionType": "addDiscount",
                "actionParams": {
                    "label": "Transceiver volume discount",
                    "disUnit": "percent",
                    "disMethod": "variable",  # Wrong disMethod
                    "disValue": 5
                }
            }
        ],
        "replaces": [],
        "explanation": "Volume discount on transceivers."
    })
    llm = FakeLLM(response_json)
    draft = generate_or_repair_rules(
        request_text="5% discount on transceivers for 50+",
        clarifications=[],
        replaces=[],
        prompt_ctx="Context with products",
        llm=llm,
    )
    rule = draft.rules[0]
    assert rule["scope"] == "Pricing"
    assert rule["triggerType"] == "updatePrice"
    assert rule["triggerParams"] == {"stage": "lineItemSubtotal"}
    assert rule["actionParams"]["disMethod"] == "fixed"
    assert rule["actionParams"]["disValue"] == 5.0


def test_quantity_sync_enforces_order_10_and_20():
    """Quantity sync pair gets triggerOrder 10 and 20 deterministically."""
    response_json = json.dumps({
        "rules": [
            {
                "name": "AddPatchCables",
                "explanation": "Adds patch cables for access points.",
                "actionType": "addDeleteProduct",
                "triggerOrder": 40,  # Arbitrary order from LLM
                "actionParams": {
                    "product": "Cat6 7 ft patch cable",
                    "productCode": "KS-CAT6-07",
                    "group": "hardware",
                    "quantity": "2"
                }
            },
            {
                "name": "SyncPatchCablesQty",
                "explanation": "Syncs patch cable quantity.",
                "actionType": "setQuantity",
                "triggerOrder": 45,  # Arbitrary order from LLM
                "actionParams": {
                    "product": "Cat6 7 ft patch cable",
                    "productCode": "KS-CAT6-07",
                    "group": "hardware",
                    "quantity": "2"
                }
            }
        ],
        "replaces": [],
        "explanation": "Adds and synchronizes patch cables."
    })
    llm = FakeLLM(response_json)
    draft = generate_or_repair_rules(
        request_text="Add 2 patch cables per AP",
        clarifications=[],
        replaces=[],
        prompt_ctx="Context",
        llm=llm,
    )
    assert len(draft.rules) == 2
    assert draft.rules[0]["actionType"] == "addDeleteProduct"
    assert draft.rules[0]["triggerOrder"] == 10
    assert draft.rules[1]["actionType"] == "setQuantity"
    assert draft.rules[1]["triggerOrder"] == 20


def test_repair_prompt_contains_error_feedback_text():
    """Repair prompt contains the error_feedback text as a numbered list."""
    previous_rules = [
        {
            "name": "BrokenRule",
            "actionType": "error",
            "triggerCondition": "INVALID_MFEL()",
            "actionParams": {"message": "test"}
        }
    ]
    error_feedback = [
        "rulesim validator: Unknown function 'INVALID_MFEL'",
        "Product code 'UNKNOWN-123' does not exist in catalog"
    ]
    llm = FakeLLM(json.dumps({"rules": [], "replaces": [], "explanation": "fixed"}))
    generate_or_repair_rules(
        request_text="Fix the broken rule",
        clarifications=[],
        replaces=[],
        prompt_ctx="Catalog context",
        llm=llm,
        previous_rules=previous_rules,
        error_feedback=error_feedback,
    )
    assert len(llm.calls) >= 1
    call_prompt = llm.calls[0]["prompt"]
    assert "=== REPAIR MODE INSTRUCTIONS ===" in call_prompt
    assert "1. rulesim validator: Unknown function 'INVALID_MFEL'" in call_prompt
    assert "2. Product code 'UNKNOWN-123' does not exist in catalog" in call_prompt
    assert "BrokenRule" in call_prompt


def test_parse_failure_returns_empty_draft_no_crash():
    """Invalid JSON output returns an empty RuleDraft without crashing."""
    llm = FakeLLM(["Completely non-JSON response", "Still invalid json text"])
    draft = generate_or_repair_rules(
        request_text="Do something impossible",
        clarifications=[],
        replaces=["OldRuleToReplace"],
        prompt_ctx="Context",
        llm=llm,
    )
    assert isinstance(draft, RuleDraft)
    assert draft.rules == []
    assert draft.replaces == ["OldRuleToReplace"]
    assert "Failed to generate valid rules" in draft.explanation


def test_unchanged_repair_output_triggers_retry():
    """If repair output equals previous_rules, a retry is triggered with the reminder message."""
    previous_rules = [
        {
            "name": "UnfixedRule",
            "explanation": "An explanation that needs a change.",
            "sourceType": "Quote",
            "sourceName": "Kestrel Standard Quote",
            "scope": "Configuration",
            "triggerType": "validate",
            "triggerAction": "",
            "triggerCondition": "1",
            "triggerParams": {},
            "triggerOrder": 100,
            "triggerStop": False,
            "actionType": "error",
            "actionParams": {"message": "Unchanged"}
        }
    ]
    error_feedback = ["Self-test failed on quote R01-a"]

    # First attempt returns the exact same rule, second attempt returns the corrected rule
    response_1 = json.dumps({
        "rules": previous_rules,
        "replaces": [],
        "explanation": "Unchanged"
    })
    corrected_rules = [
        {
            "name": "FixedRule",
            "explanation": "A corrected rule explanation.",
            "sourceType": "Quote",
            "sourceName": "Kestrel Standard Quote",
            "scope": "Configuration",
            "triggerType": "validate",
            "triggerAction": "",
            "triggerCondition": "PROD_QTY('ARC-S200-EXP', 'hardware') > 0",
            "triggerParams": {},
            "triggerOrder": 100,
            "triggerStop": False,
            "actionType": "error",
            "actionParams": {"message": "Corrected"}
        }
    ]
    response_2 = json.dumps({
        "rules": corrected_rules,
        "replaces": [],
        "explanation": "Corrected"
    })

    llm = FakeLLM([response_1, response_2])
    draft = generate_or_repair_rules(
        request_text="Fix quote failure",
        clarifications=[],
        replaces=[],
        prompt_ctx="Context",
        llm=llm,
        previous_rules=previous_rules,
        error_feedback=error_feedback,
    )

    # Must have called LLM twice
    assert llm.call_count == 2
    # Second call prompt must contain the reminder
    assert "Your previous output changed nothing. Re-read the errors and change the failing part." in llm.calls[1]["prompt"]
    # Final draft reflects the corrected rules
    assert len(draft.rules) == 1
    assert draft.rules[0]["name"] == "FixedRule"


# ---------------------------------------------------------------------------
# Additional Helper & Parser Unit Tests
# ---------------------------------------------------------------------------

def test_parse_response_markdown_fences():
    raw = """```json
{
  "rules": [],
  "replaces": [],
  "explanation": "fenced explanation"
}
```"""
    parsed = parse_response(raw)
    assert parsed is not None
    assert parsed["explanation"] == "fenced explanation"


def test_parse_response_surrounding_prose():
    raw = """Here is your rule:
{
  "rules": [{"name": "MyRule"}],
  "replaces": []
}
Hope this helps!"""
    parsed = parse_response(raw)
    assert parsed is not None
    assert len(parsed["rules"]) == 1
    assert parsed["rules"][0]["name"] == "MyRule"


def test_apply_hard_fixes_dedup_and_replaces():
    parsed = {
        "rules": [
            {
                "name": "RuleA",
                "actionType": "error",
                "actionParams": {"message": "Duplicate"},
                "triggerCondition": "1",
            },
            {
                "name": "RuleB",
                "actionType": "error",
                "actionParams": {"message": "Duplicate"},
                "triggerCondition": "1",
            },
        ],
        "replaces": ["HallucinatedRule"],
    }
    fixed = apply_hard_fixes(parsed, ["ManagerApprovalDiscount"])
    assert len(fixed["rules"]) == 1
    assert fixed["replaces"] == ["ManagerApprovalDiscount"]
