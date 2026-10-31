"""Stage 2 Rule Generator & Repair Module: synthesizes valid Mobileforce JSON rules and MFEL expressions."""
import json
from .contracts import RuleDraft

RULE_GEN_SYSTEM_PROMPT = """You are an expert CPQ Rule Engineer for Mobileforce.
Translate the Admin Request (and any Admin Clarification) into valid Mobileforce CPQ rules JSON.

Return a JSON object with this exact structure:
{
  "replaces": ["ExistingRuleNameIfEdited", ...],
  "explanation": "1-2 plain-English sentences explaining what the rule(s) do and when they fire.",
  "rules": [ ...list of rule objects... ]
}

=== STRICT RULE JSON & MFEL SPECIFICATION ===
1. Every rule object MUST have these exact fields:
   - "name": Letters and digits ONLY (PascalCase, NO spaces or underscores, e.g., "DrivesInFours"). Must NOT reuse the name of an existing rule unless that name is in `replaces`.
   - "explanation": 1-2 plain-English sentences for an admin.
   - "sourceType": Always "Quote"
   - "sourceName": Always "Kestrel Standard Quote"
   - "scope": "Configuration" | "Pricing" | "Approval"
   - "triggerType":
     * For "Configuration": "validate", "updateProductGroup", or "pageLoad"
     * For "Pricing": "updatePrice"
     * For "Approval": "checkApproval"
   - "triggerAction": Always ""
   - "triggerCondition": Valid MFEL expression WITHOUT a leading '='.
   - "triggerParams": Always {} EXCEPT when triggerType == "updatePrice", where it MUST be {"stage": "lineItemSubtotal"}.
   - "triggerOrder": Number (e.g., 40 for addDeleteProduct, 45 for setQuantity, 100 for validate, 10 for updatePrice/checkApproval).
   - "triggerStop": false
   - "actionType" & "actionParams":
     * validate -> "error" or "warning", actionParams: {"message": "..."}
     * updateProductGroup ->
       - "addProduct" or "addDeleteProduct": {"product": "<Exact CSV Name from>", "productCode": "<Exact Code>", "group": "hardware"|"software"|"services", "quantity": "<number string or =MFEL_FORMULA>"}
       - "setQuantity": {"product": "<Exact CSV Name from>", "productCode": "<Exact Code>", "group": "hardware"|"software"|"services", "quantity": "<number string or =MFEL_FORMULA>"}
       - "deleteProduct": {"product": "<Exact CSV Name from>", "productCode": "<Exact Code>", "group": "hardware"|"software"|"services"}
     * updatePrice -> "addDiscount": {"label": "...", "disUnit": "percent"|"amount", "disMethod": "fixed", "disValue": <number>}
     * checkApproval -> "needsApproval": {"reason": "...", "approver": "Sales Managers"|"VP Sales"}

2. CRITICAL PATTERNS & MFEL IDIOMS:
   - AUTO-ADD & KEEP QUANTITY MATCHED ("add X per Y, keep count in step, remove when gone"):
     You MUST emit TWO rules:
     Rule 1 (`triggerOrder`: 40): `actionType`: `"addDeleteProduct"`, `triggerCondition`: `<Y_qty> > 0`, `quantity`: `"=<formula>"`
     Rule 2 (`triggerOrder`: 45): `actionType`: `"setQuantity"`, `triggerCondition`: `<Y_qty> > 0`, `quantity`: `"=<formula>"`
   - ADD IF MISSING & KEEP MATCHED, WITHOUT REMOVING WHEN GONE (e.g. "When quote has X and no Y, add Z for same seats and keep matched"):
     Emit TWO rules:
     Rule 1 (`triggerOrder`: 40): `actionType`: `"addProduct"`, `triggerCondition`: `<cond>`, `quantity`: `"=<formula>"`
     Rule 2 (`triggerOrder`: 45): `actionType`: `"setQuantity"`, `triggerCondition`: `<cond>`, `quantity`: `"=<formula>"`
   - ROUNDING UP / CEILING DIVISION IN MFEL:
     MFEL has `INT(x)` (floor), NOT `CEIL(x)`.
     * "1 per 10 items, or part of 10 (rounded up)" -> `"=INT((<qty_expr> + 9) / 10)"`
     * "2 per item, rounded up to a full pack of 10" -> `"=10 * INT((2 * <qty_expr> + 9) / 10)"`
   - RACK SERVERS vs TOWER SERVERS:
     Category `'Hardware/Servers'` includes BOTH Rack servers (`ARC-R250-B`, `ARC-R450-B`, `ARC-R650-B`) and Tower servers (`ARC-T150-B`).
     If a rule applies ONLY to Rack servers, sum their specific quantities:
     `(PROD_QTY('ARC-R250-B', 'hardware') + PROD_QTY('ARC-R450-B', 'hardware') + PROD_QTY('ARC-R650-B', 'hardware'))`
   - MULTIPLES OF N:
     Use modulo: `PROD_QTY('ARC-HDD-12T', 'hardware') % 4 != 0`
   - PER-LINE REP DISCOUNT CHECK (e.g. "any software line has a rep discount above 10%"):
     Use `THERE_EXISTS(software, s, s.cpq_user_discount_type == 'percent' && s.cpq_user_discount > 10)`
   - PRICING RULES (`updatePrice`):
     Evaluated once per line item! Available line variables are `cpq_code`, `cpq_quantity`, `cpq_list_total_price`.
     Example (5% off every transceiver line when quote has >= 50 transceivers total):
     `triggerCondition`: `PROD_IN_CAT(cpq_code, 'Hardware/Networking/Transceivers') && CAT_QTY('Hardware/Networking/Transceivers', 'hardware') >= 50`
     Example ($500 off server installation line when quote has >= 10 servers):
     `triggerCondition`: `cpq_code == 'KS-INST-SRV' && CAT_QTY('Hardware/Servers', 'hardware') >= 10`
   - SECTION SUBTOTAL VARIABLES (Available in Approval & Validation rules):
     `hardware_cpq_list_subtotal`, `hardware_cpq_system_subtotal`, `hardware_cpq_net_subtotal` (and same for `software_` and `services_`).
   - REMOVING A REQUIREMENT ENTIRELY (e.g. "We no longer need manager approval for discounts. Remove that requirement."):
     Return `"rules": []` and `"replaces": ["ManagerApprovalDiscount"]`.
"""


def generate_or_repair_rules(
    request_text: str,
    clarifications: list[dict],
    replaces: list[str],
    prompt_ctx: str,
    llm,
    previous_rules: list[dict] = None,
    error_feedback: list[str] = None,
) -> RuleDraft:
    clar_text = ""
    if clarifications:
        clar_text = "\n=== ADMIN CLARIFICATIONS ===\n" + "\n".join(
            f"Q: {c['question']}\nA: {c['answer']}" for c in clarifications
        )

    repair_text = ""
    if previous_rules is not None and error_feedback:
        repair_text = (
            "\n=== PREVIOUS ATTEMPT FAILED VALIDATION / SIMULATION ===\n"
            f"Previous Rules JSON:\n{json.dumps(previous_rules, indent=2)}\n\n"
            "Errors to fix:\n" + "\n".join(f"- {e}" for e in error_feedback) + "\n"
            "Fix all errors above and return the corrected JSON."
        )

    user_prompt = (
        f"{prompt_ctx}\n\n"
        f"=== ADMIN REQUEST ===\n{request_text}\n"
        f"{clar_text}\n"
        f"Suggested existing rules to replace (if editing/removing): {json.dumps(replaces)}\n"
        f"{repair_text}\n"
        "Generate the JSON response now."
    )

    data = llm.chat_json(RULE_GEN_SYSTEM_PROMPT, user_prompt, temperature=0.0)
    rules = data.get("rules", [])
    out_replaces = data.get("replaces", replaces)
    explanation = data.get("explanation", "")
    if not explanation and rules:
        explanation = " ".join(r.get("explanation", "") for r in rules if r.get("explanation"))

    return RuleDraft(
        rules=rules if isinstance(rules, list) else [],
        replaces=out_replaces if isinstance(out_replaces, list) else replaces,
        explanation=explanation or "Updated rules per admin request.",
    )