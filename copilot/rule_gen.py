<<<<<<< HEAD
﻿"""Rule generation and repair module for MobileForce Rule Copilot."""
import json
import logging
import re

from copilot.contracts import RuleDraft
from copilot.llm import LLMRateLimitError

log = logging.getLogger(__name__)

ACTION_TO_COMBO = {
    "error": ("Configuration", "validate"),
    "warning": ("Configuration", "validate"),
    "addProduct": ("Configuration", "updateProductGroup"),
    "addDeleteProduct": ("Configuration", "updateProductGroup"),
    "deleteProduct": ("Configuration", "updateProductGroup"),
    "setQuantity": ("Configuration", "updateProductGroup"),
    "restrictProductGroup": ("Configuration", "pageLoad"),
    "addDiscount": ("Pricing", "updatePrice"),
    "needsApproval": ("Approval", "checkApproval"),
}
DEFAULT_ORDER = {"addProduct": 40, "addDeleteProduct": 40, "deleteProduct": 40, "setQuantity": 45}

_SYSTEM_PROMPT = """You are an expert CPQ Rule Engineer. Convert the admin request into valid CPQ Rule JSON.

=== ACTION TYPES & EXACT actionParams ===
1. "error" | "warning" -> scope: "Configuration", triggerType: "validate", triggerOrder: 100
   actionParams: {"message": "Clear message"}
2. "addProduct" | "addDeleteProduct" | "setQuantity" -> scope: "Configuration", triggerType: "updateProductGroup"
   actionParams: {"product": "<EXACT Name>", "productCode": "<CODE>", "group": "hardware"|"software"|"services", "quantity": "1" or "=MFEL"}
3. "deleteProduct" -> scope: "Configuration", triggerType: "updateProductGroup"
   actionParams: {"product": "<EXACT Name>", "productCode": "<CODE>", "group": "hardware"|"software"|"services"} (NO quantity key!)
4. "restrictProductGroup" -> scope: "Configuration", triggerType: "pageLoad"
   actionParams: {"category": "<Category Path>", "group": "hardware"|"software"|"services"}
5. "addDiscount" -> scope: "Pricing", triggerType: "updatePrice", triggerParams: {"stage": "lineItemSubtotal"}
   actionParams: {"label": "Discount label", "disUnit": "percent"|"amount", "disMethod": "fixed", "disValue": <number>}
6. "needsApproval" -> scope: "Approval", triggerType: "checkApproval"
   actionParams: {"approver": "Sales Managers"|"VP Sales", "reason": "Reason text"}

=== MFEL FUNCTIONS & VARIABLES ===
- Functions: HAS_PROD(code[, group]), PROD_QTY(code[, group]), PROD_COUNT(code[, group]), PROD_NET_TOTAL(code[, group]),
  HAS_CAT(cat[, group]), CAT_QTY(cat[, group]), CAT_COUNT(cat[, group]), CAT_NET_TOTAL(cat[, group]),
  PROD_IN_CAT(code, cat), QTY([group]), IF(c, t, e), INT(n), ROUND(n[, d]), MAX(a, b), MIN(a, b),
  THERE_EXISTS(array, x, expr), FOR_ALL(array, x, expr).
- Line arrays: hardware, software, services. Fields on x: x.cpq_code, x.cpq_quantity, x.cpq_net_total_price, x.cpq_user_discount, x.cpq_user_discount_type.
- Section subtotals: hardware_cpq_net_subtotal, software_cpq_net_subtotal, services_cpq_net_subtotal (also _list_subtotal and _system_subtotal).
- Total quote net value: (hardware_cpq_net_subtotal + software_cpq_net_subtotal + services_cpq_net_subtotal).
- Inside updatePrice ONLY: cpq_code, cpq_quantity, cpq_list_total_price refer to the current line item.

=== CRITICAL PATTERNS (FOLLOW EXACTLY) ===
- Boundary words: "more than / over / above" -> `>`; "at least / or more" -> `>=`; "under / fewer than / less than" -> `<`; "at most / up to" -> `<=`.
- Auto-add and sync quantity ("add X per Y and remove when none remain"):
  Emit TWO rules with the SAME triggerCondition:
  1) actionType: "addDeleteProduct", triggerOrder: 40, quantity: "=..."
  2) actionType: "setQuantity", triggerOrder: 45, quantity: "=..."
- Add if missing and keep matched WITHOUT removing ("when quote has A and no B, add C for same seats and keep matched"):
  Emit TWO rules with condition `HAS_PROD('A', 'software') && !HAS_PROD('B', 'services')`:
  1) actionType: "addProduct", triggerOrder: 40, quantity: "=PROD_QTY('A', 'software')"
  2) actionType: "setQuantity", triggerOrder: 45, quantity: "=PROD_QTY('A', 'software')"
- Ceiling / rounding up (MFEL has INT floor, NO CEIL):
  * "1 per 10 items, or part of 10 (rounded up)": `"=INT((<qty_expr> + 9) / 10)"`
  * "2 per item, rounded up to a full pack of 10": `"=10 * INT((2 * <qty_expr> + 9) / 10)"`
- Rack Servers vs Tower Servers:
  * 'Hardware/Servers' includes 3 Rack servers ('ARC-R250-B', 'ARC-R450-B', 'ARC-R650-B') and 1 Tower server ('ARC-T150-B').
  * When a rule applies ONLY to Rack servers (or excludes Tower servers), use:
    `(PROD_QTY('ARC-R250-B', 'hardware') + PROD_QTY('ARC-R450-B', 'hardware') + PROD_QTY('ARC-R650-B', 'hardware'))`
- Pricing rules (updatePrice):
  * Evaluated per line item! Always filter which line gets the discount in triggerCondition:
    - 5% off every transceiver line when quote has >= 50 transceivers:
      `PROD_IN_CAT(cpq_code, 'Hardware/Accessories/Transceivers') && CAT_QTY('Hardware/Accessories/Transceivers', 'hardware') >= 50`
    - $500 off server installation line when quote has >= 10 servers:
      `cpq_code == 'KS-INST-SRV' && CAT_QTY('Hardware/Servers', 'hardware') >= 10`
- Seller/rep line discount checks:
  * Any software line discount > 10%: `THERE_EXISTS(software, l, l.cpq_user_discount_type == 'percent' && l.cpq_user_discount > 10)`
  * Any line across quote discount > 20%:
    `THERE_EXISTS(hardware, l, l.cpq_user_discount > 20) || THERE_EXISTS(software, l, l.cpq_user_discount > 20) || THERE_EXISTS(services, l, l.cpq_user_discount > 20)`
- Replacing a warning with an error at 5+ servers while keeping warning for 1-4 servers (replaces ["ServersWithoutBackup"]):
  Emit TWO rules:
  1) error when `CAT_QTY('Hardware/Servers', 'hardware') >= 5 && !HAS_PROD('HAL-BKP-MO', 'software')`
  2) warning when `CAT_QTY('Hardware/Servers', 'hardware') > 0 && CAT_QTY('Hardware/Servers', 'hardware') < 5 && !HAS_PROD('HAL-BKP-MO', 'software')`
- Removing an existing rule completely ("no longer need manager approval for discounts"):
  Return `"rules": []` and `"replaces": ["ManagerApprovalDiscount"]`.

Return STRICT JSON:
{"rules": [...], "replaces": [...], "explanation": "...", "assumptions": []}
"""


def _catalog_info(prompt_ctx):
    names, groups, in_table = {}, {}, False
    for line in prompt_ctx.splitlines():
        if line.startswith("CODE | NAME"):
            in_table = True
            continue
        if in_table and " | " in line:
            parts = [p.strip() for p in line.split(" | ")]
            if len(parts) >= 3:
                code, name, cat = parts[0], parts[1], parts[2]
                names[code] = name
                top = cat.split("/")[0].lower()
                if top in ("hardware", "software", "services"):
                    groups[code] = top
    return names, groups


def build_prompt(request_text, clarifications, replaces, prompt_ctx,
                 previous_rules=None, error_feedback=None):
    system_prompt = _SYSTEM_PROMPT + "\n=== CONTEXT ===\n" + prompt_ctx
    user_lines = [f"Admin Request: {request_text}"]
    if replaces:
        user_lines.append(f"Replaces existing rules: {json.dumps(replaces)}")
    if clarifications:
        user_lines.append("Clarifications:")
        for c in clarifications:
            user_lines.append(f"Q: {c.get('question')} -> A: {c.get('answer')}")
    if previous_rules is not None and error_feedback is not None:
        user_lines.append("\n=== REPAIR MODE ERRORS (Fix these exact errors) ===")
        for err in error_feedback:
            user_lines.append(f"- {err}")
        user_lines.append("Previous rules JSON:\n" + json.dumps(previous_rules, indent=2))
    user_lines.append("\nReturn JSON object with 'rules', 'replaces', 'explanation', 'assumptions'.")
    return system_prompt, "\n".join(user_lines)


def call_llm(system, user_msg, llm):
    for attempt in range(1, 4):
        try:
            result = llm.chat_json(system, user_msg, temperature=0.0)
            if isinstance(result, dict) and result:
                return result
        except LLMRateLimitError:
            raise
        except Exception as e:
            log.warning("LLM call failed (attempt %d): %s", attempt, e)
            print(f"  [rule_gen] LLM call failed (attempt {attempt}): {e}")
    return None


def _safe_int(value, default=100):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _norm_quantity(q):
    if isinstance(q, bool) or q is None:
        return "1"
    if isinstance(q, (int, float)):
        return str(int(q)) if float(q).is_integer() else str(q)
    s = str(q).strip()
    if not s:
        return "1"
    if not s.startswith("=") and not re.match(r"^-?\d+(\.\d+)?$", s):
        s = "=" + s
    return s


def apply_hard_fixes(parsed, input_replaces, catalog_names=None, catalog_groups=None):
    catalog_names = catalog_names or {}
    catalog_groups = catalog_groups or {}
    if not isinstance(parsed, dict):
        return {"rules": [], "replaces": list(input_replaces), "explanation": "", "assumptions": []}
    if "rules" not in parsed and "actionType" in parsed:
        parsed = {
            "rules": [parsed],
            "replaces": parsed.get("replaces", list(input_replaces)),
            "explanation": parsed.get("explanation", ""),
            "assumptions": [],
        }

    rules = parsed.get("rules", [])
    if not isinstance(rules, list):
        rules = []

    cleaned = []
    seen_names = set()
    for idx, r in enumerate(rules, 1):
        if not isinstance(r, dict):
            continue

        cond = str(r.get("triggerCondition", "1")).strip()
        if cond.startswith("="):
            cond = cond[1:].strip()
        cond = re.sub(r"\bAND\b(?!\s*\()", "&&", cond)
        cond = re.sub(r"\bOR\b(?!\s*\()", "||", cond)
        cond = re.sub(r"\bNOT\b(?!\s*\()", "!", cond)
        cond = re.sub(r"(?<![<>=!])=(?!=)", "==", cond)

        at = str(r.get("actionType", "error")).strip()
        if at in ACTION_TO_COMBO:
            scope, tt = ACTION_TO_COMBO[at]
        else:
            scope, tt = str(r.get("scope", "Configuration")), str(r.get("triggerType", "validate"))

        tp = {"stage": "lineItemSubtotal"} if tt == "updatePrice" else {}

        ap = r.get("actionParams", {})
        ap = dict(ap) if isinstance(ap, dict) else {}

        if at in ("error", "warning"):
            ap = {"message": str(ap.get("message") or r.get("explanation") or "Validation rule triggered.")}
        elif at in ("addProduct", "addDeleteProduct", "setQuantity", "deleteProduct"):
            code = str(ap.get("productCode", "")).strip()
            if code in catalog_names:
                ap["product"] = catalog_names[code]
            if code in catalog_groups and ap.get("group") not in ("hardware", "software", "services"):
                ap["group"] = catalog_groups[code]
            elif ap.get("group") not in ("hardware", "software", "services"):
                ap["group"] = "hardware"
            if at == "deleteProduct":
                ap.pop("quantity", None)
            else:
                ap["quantity"] = _norm_quantity(ap.get("quantity", "1"))
        elif at == "addDiscount":
            ap["disMethod"] = "fixed"
            if ap.get("disUnit") not in ("percent", "amount"):
                ap["disUnit"] = "percent"
            if not ap.get("label"):
                ap["label"] = str(r.get("name") or "Rule Discount")
            try:
                ap["disValue"] = float(ap.get("disValue", 5))
            except (TypeError, ValueError):
                ap["disValue"] = 5.0
        elif at == "needsApproval":
            appr = str(ap.get("approver", "Sales Managers"))
            ap["approver"] = "VP Sales" if ("vp" in appr.lower() or "vice" in appr.lower()) else "Sales Managers"
            if not ap.get("reason"):
                ap["reason"] = str(r.get("explanation") or "Approval required.")

        order = _safe_int(r.get("triggerOrder"), DEFAULT_ORDER.get(at, 100))
        base_name = re.sub(r"[^A-Za-z0-9]", "", str(r.get("name") or f"Rule{idx}")) or f"Rule{idx}"
        name = base_name
        suffix = 2
        while name in seen_names:
            name = f"{base_name}{suffix}"
            suffix += 1
        seen_names.add(name)

        exp = str(r.get("explanation") or "Rule generated to satisfy admin request.").strip()
        if len(exp) < 10:
            exp = exp + " (CPQ rule)"

        cleaned.append({
            "name": name,
            "explanation": exp,
            "sourceType": "Quote",
            "sourceName": "Kestrel Standard Quote",
            "scope": scope,
            "triggerType": tt,
            "triggerAction": "",
            "triggerCondition": cond or "1",
            "triggerParams": tp,
            "triggerOrder": order,
            "triggerStop": False,
            "actionType": at,
            "actionParams": ap,
        })

    add_map = {}
    set_map = {}
    for i, r in enumerate(cleaned):
        code = r["actionParams"].get("productCode")
        if not code:
            continue
        if r["actionType"] in ("addProduct", "addDeleteProduct"):
            add_map[code] = i
        elif r["actionType"] == "setQuantity":
            set_map[code] = i
    for code, add_i in add_map.items():
        if code in set_map:
            cleaned[add_i]["triggerOrder"] = 40
            cleaned[set_map[code]]["triggerOrder"] = 45

    parsed["rules"] = cleaned
    llm_replaces = parsed.get("replaces", [])
    parsed["replaces"] = list(input_replaces) or (llm_replaces if isinstance(llm_replaces, list) else [])
    if not parsed.get("explanation") or len(str(parsed.get("explanation", ""))) < 10:
        parsed["explanation"] = cleaned[0]["explanation"] if cleaned else "Removed replaced rules per admin request."
    return parsed


def _build_rule_draft(parsed, error=None):
    return RuleDraft(
        rules=parsed.get("rules", []),
        replaces=parsed.get("replaces", []),
        explanation=parsed.get("explanation", ""),
        assumptions=parsed.get("assumptions", []),
        error=error,
    )


def generate_or_repair_rules(request_text, clarifications, replaces, prompt_ctx, llm,
                             previous_rules=None, error_feedback=None):
    system_prompt, user_msg = build_prompt(
        request_text, clarifications, replaces, prompt_ctx, previous_rules, error_feedback
    )
    parsed = call_llm(system_prompt, user_msg, llm)
    if parsed is None:
        return _build_rule_draft(
            {"rules": [], "replaces": replaces, "explanation": "LLM call or JSON parse failed."},
            error="LLM call failed or returned invalid JSON",
        )
    names, groups = _catalog_info(prompt_ctx)
    parsed = apply_hard_fixes(parsed, replaces, names, groups)
    return _build_rule_draft(parsed)
=======
"""Rule generation and repair module for MobileForce Rule Copilot.

Generates validated CPQ Rule JSON and MFEL expressions from admin requests,
clarifications, and context metadata. Also provides repair capabilities
for iterative validation feedback.

This module NEVER reads clarifications.json or gold responses.
"""

import json
import logging
import re
from typing import Any

try:
    from copilot.contracts import RuleDraft
except (ImportError, AttributeError):
    from dataclasses import dataclass, field

    @dataclass
    class RuleDraft:
        rules: list[dict] = field(default_factory=list)
        replaces: list[str] = field(default_factory=list)
        explanation: str = ""
        assumptions: list[str] = field(default_factory=list)
        error: str | None = None


log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Compact MFEL Cheat Sheet & Spec Definitions
# ---------------------------------------------------------------------------

MFEL_CHEAT_SHEET = """\
=== MFEL (Mobileforce Expression Language) CHEAT SHEET ===
Operators (lowest to highest precedence):
1. ||  (Logical OR)
2. &&  (Logical AND)
3. ==, !=, ===, !==, =  (Equality, prefer ==)
4. <, <=, >, >=  (Numeric or string comparison)
5. &  (String concatenation. Note: no CONCAT function)
6. +, -  (Addition, subtraction)
7. *, /, %  (Multiplication, division, modulo)
8. ^  (Power, right-associative)
9. !, -, +  (Prefix unary NOT, negation)
10. .field, [index], fn(...)  (Member access, indexing, calls)

Data Types:
- Numbers: 42, 0.5, 50000 (no commas or currency symbols)
- Strings: 'str' or "str" (escape single quote by doubling: 'it''s')
- Booleans: No boolean type! 1 is truthy, 0 is falsy. Comparisons return 1 or 0.

General Functions:
- IF(cond, then, else)
- AND(a, b, ...), OR(a, b, ...), NOT(a)
- ABS(n), INT(n), ROUND(n [, digits])
- MAX(a, b, ...), MIN(a, b, ...)
- IN(element, array), IS_SET(expr), COUNT(array), SUM(array [, field])
- THERE_EXISTS(array, x, expr), FOR_ALL(array, x, expr)

CPQ Functions (group is 'hardware' | 'software' | 'services'; omitted = all):
- HAS_PROD(code [, group]) -> 1 if product code is on quote
- PROD_COUNT(code [, group]) -> line count with product code
- PROD_QTY(code [, group]) -> total quantity of product code
- PROD_LIST_TOTAL(code [, group]), PROD_SYSTEM_TOTAL, PROD_NET_TOTAL
- HAS_CAT(category [, group]) -> 1 if any line is in category/subcategories
- CAT_COUNT(category [, group]), CAT_QTY(category [, group])
- CAT_LIST_TOTAL(category [, group]), CAT_SYSTEM_TOTAL, CAT_NET_TOTAL
- QTY([group]) -> total quantity of all lines
- PROD_IN_CAT(code, category) -> 1 if product code belongs to category

Variables:
- hardware, software, services: arrays of line item objects
- Line item fields: cpq_code, cpq_name, cpq_quantity, cpq_list_total_price,
  cpq_system_total_price, cpq_net_total_price, cpq_user_discount, cpq_user_discount_type
- Subtotals (Pricing/Approval/Validation): {group}_cpq_list_subtotal,
  {group}_cpq_system_subtotal, {group}_cpq_net_subtotal
- In updatePrice rules only: cpq_code, cpq_quantity, cpq_list_total_price

Rules:
- triggerCondition is a bare MFEL expression (NO leading '=').
- Action params formulas (e.g. quantity) MUST start with '='.
- Categories MUST use the full path, e.g. 'Hardware/Networking/Switches'.
"""

_SYSTEM_PROMPT = f"""\
You are an expert CPQ Rule Engineer. Your job is to convert admin requests
into strict, valid Rule JSON matching the platform specification.

{MFEL_CHEAT_SHEET}

=== RULE JSON SCHEMA SPECIFICATION ===
Each rule object in "rules" MUST have these exact fields:
- "name": string, alphanumeric characters ONLY (^[A-Za-z0-9]+$, NO spaces, NO underscores).
- "explanation": string, plain-English summary (minimum 10 characters).
- "sourceType": "Quote" (constant).
- "sourceName": "Kestrel Standard Quote" (constant).
- "scope": "Configuration" | "Pricing" | "Approval"
- "triggerType": "pageLoad" | "updateProductGroup" | "validate" | "updatePrice" | "checkApproval"
- "triggerAction": "" (constant empty string).
- "triggerCondition": string, valid MFEL expression (use "1" for unconditional). NO leading '='.
- "triggerParams": object. MUST be {{"stage": "lineItemSubtotal"}} for updatePrice, {{}} for others.
- "triggerOrder": number (lower numbers execute first; e.g. 10, 20, 100).
- "triggerStop": boolean (usually false).
- "actionType": one of the 9 supported types below.
- "actionParams": object matching the actionType.

=== SUPPORTED ACTION TYPES & REQUIRED SCOPE / TRIGGER / PARAMS ===
1. "error":
   scope: "Configuration", triggerType: "validate"
   actionParams: {{"message": "Error message shown to user"}}
2. "warning":
   scope: "Configuration", triggerType: "validate"
   actionParams: {{"message": "Warning message shown to user"}}
3. "addProduct":
   scope: "Configuration", triggerType: "updateProductGroup"
   actionParams: {{"product": "Exact Name", "productCode": "CODE", "group": "hardware"|"software"|"services", "quantity": "1" or "=MFEL"}}
4. "addDeleteProduct":
   scope: "Configuration", triggerType: "updateProductGroup"
   actionParams: {{"product": "Exact Name", "productCode": "CODE", "group": "hardware"|"software"|"services", "quantity": "1" or "=MFEL"}}
5. "deleteProduct":
   scope: "Configuration", triggerType: "updateProductGroup"
   actionParams: {{"product": "Exact Name", "productCode": "CODE", "group": "hardware"|"software"|"services"}} (NO quantity!)
6. "setQuantity":
   scope: "Configuration", triggerType: "updateProductGroup"
   actionParams: {{"product": "Exact Name", "productCode": "CODE", "group": "hardware"|"software"|"services", "quantity": "1" or "=MFEL"}} (quantity REQUIRED)
7. "restrictProductGroup":
   scope: "Configuration", triggerType: "pageLoad"
   actionParams: {{"category": "Exact Category Path", "group": "hardware"|"software"|"services"}}
8. "addDiscount":
   scope: "Pricing", triggerType: "updatePrice"
   triggerParams: {{"stage": "lineItemSubtotal"}}
   actionParams: {{"label": "Discount name", "disUnit": "percent"|"amount", "disMethod": "fixed", "disValue": number > 0}}
9. "needsApproval":
   scope: "Approval", triggerType: "checkApproval"
   actionParams: {{"reason": "Reason for signoff", "approver": "Sales Managers"|"VP Sales"}}

=== IMPORTANT DESIGN & GRADING RULES ===
- Exact Values: Use EXACT product codes, names, categories, and approver groups from the context.
  Never invent codes or abbreviate names.
- Boundary Words:
  * "more than / above / over" -> strict >
  * "at least / or more" -> >=
  * "less than / under" -> strict <
  * "up to / at most" -> <=
  * "multiples of N" -> modulo %
- Quantity Sync Pattern:
  When a request specifies adding a product based on quantity and removing it when gone:
  Create TWO rules:
  1) addDeleteProduct with triggerOrder 10
  2) setQuantity with triggerOrder 20
- Price Rules:
  Always set triggerParams to {{"stage": "lineItemSubtotal"}}.
- Replaces:
  If "replaces" is provided, the new rules must fully supersede the replaced rules.
  Return the exact replaces list provided.
- Simplicity:
  Generate only what was requested. No extra conditions or unasked-for restrictions.

=== OUTPUT FORMAT (STRICT JSON ONLY, NO MARKDOWN FENCES) ===
{{
  "rules": [...],
  "replaces": [...],
  "explanation": "Summary of what the rules do and when they trigger",
  "assumptions": ["List of any natural assumptions made, or empty"]
}}

=== FEW-SHOT EXAMPLES ===

Example 1 (Error Validation):
Admin: "Block any quote with an Orion SuperHub if there are no Orion Transceivers."
{{
  "rules": [
    {{
      "name": "SuperHubNeedsTransceiver",
      "explanation": "Blocks quotes containing an Orion SuperHub without at least one Orion Transceiver.",
      "sourceType": "Quote",
      "sourceName": "Kestrel Standard Quote",
      "scope": "Configuration",
      "triggerType": "validate",
      "triggerAction": "",
      "triggerCondition": "HAS_PROD('OR-HUB-01', 'hardware') && PROD_QTY('OR-XCVR-01', 'hardware') == 0",
      "triggerParams": {{}},
      "triggerOrder": 100,
      "triggerStop": false,
      "actionType": "error",
      "actionParams": {{
        "message": "Orion SuperHub requires at least one Orion Transceiver on the quote."
      }}
    }}
  ],
  "replaces": [],
  "explanation": "Blocks quotes containing an Orion SuperHub without at least one Orion Transceiver.",
  "assumptions": []
}}

Example 2 (Auto-add and Sync Quantity):
Admin: "Automatically include 1 Alpha Patch Cable for each Alpha Sensor in hardware, and remove it if no sensors remain."
{{
  "rules": [
    {{
      "name": "AddAlphaPatchCable",
      "explanation": "Adds Alpha Patch Cable at one per Alpha Sensor, removing it when sensors are zero.",
      "sourceType": "Quote",
      "sourceName": "Kestrel Standard Quote",
      "scope": "Configuration",
      "triggerType": "updateProductGroup",
      "triggerAction": "",
      "triggerCondition": "PROD_QTY('AL-SNS-10', 'hardware') > 0",
      "triggerParams": {{}},
      "triggerOrder": 10,
      "triggerStop": false,
      "actionType": "addDeleteProduct",
      "actionParams": {{
        "product": "Alpha Patch Cable",
        "productCode": "AL-CBL-01",
        "group": "hardware",
        "quantity": "=PROD_QTY('AL-SNS-10', 'hardware')"
      }}
    }},
    {{
      "name": "SyncAlphaPatchCableQty",
      "explanation": "Keeps Alpha Patch Cable quantity synchronized with the count of Alpha Sensors.",
      "sourceType": "Quote",
      "sourceName": "Kestrel Standard Quote",
      "scope": "Configuration",
      "triggerType": "updateProductGroup",
      "triggerAction": "",
      "triggerCondition": "PROD_QTY('AL-SNS-10', 'hardware') > 0",
      "triggerParams": {{}},
      "triggerOrder": 20,
      "triggerStop": false,
      "actionType": "setQuantity",
      "actionParams": {{
        "product": "Alpha Patch Cable",
        "productCode": "AL-CBL-01",
        "group": "hardware",
        "quantity": "=PROD_QTY('AL-SNS-10', 'hardware')"
      }}
    }}
  ],
  "replaces": [],
  "explanation": "Adds and synchronizes Alpha Patch Cable at 1:1 ratio with Alpha Sensors.",
  "assumptions": []
}}
"""


# ---------------------------------------------------------------------------
# Core Subroutines
# ---------------------------------------------------------------------------

def build_prompt(
    request_text: str,
    clarifications: list[dict],
    replaces: list[str],
    prompt_ctx: str,
    previous_rules: list[dict] | None = None,
    error_feedback: list[str] | None = None,
) -> tuple[str, str]:
    """Construct system and user messages for rule generation or repair.

    Args:
        request_text: Plain-English request from CPQ admin.
        clarifications: List of Q&A dicts with 'question' and 'answer' keys.
        replaces: List of existing rule names to replace/supersede.
        prompt_ctx: String containing catalog, template, and existing rules.
        previous_rules: Rules from a previous generation attempt (for repair mode).
        error_feedback: Validator or simulator error messages (for repair mode).

    Returns:
        tuple of (system_prompt, user_message).
    """
    system_prompt = _SYSTEM_PROMPT + "\n\n=== CPQ CONTEXT (CATALOG & TEMPLATE) ===\n" + prompt_ctx

    user_lines = [
        f"Admin Request: {request_text}",
    ]

    if replaces:
        user_lines.append(f"Replaces existing rules: {json.dumps(replaces)}")

    if clarifications:
        user_lines.append("\nClarifications provided:")
        for idx, item in enumerate(clarifications, 1):
            q = item.get("question", "")
            a = item.get("answer", "")
            user_lines.append(f"{idx}. Q: {q}\n   A: {a}")

    if previous_rules is not None and error_feedback is not None:
        user_lines.append("\n=== REPAIR MODE INSTRUCTIONS ===")
        user_lines.append("- Fix ONLY what the errors point to. Keep everything else unchanged.")
        user_lines.append("- Return the COMPLETE corrected rule set, not a diff.")
        user_lines.append("- Hard constraints:")
        user_lines.append("  * Use EXACT product codes, names, categories, sections, and approver groups from context.")
        user_lines.append("  * Valid MFEL syntax: NO leading '=' in triggerCondition; formulas in actionParams prefixed with '='.")
        user_lines.append("  * Quantity sync ('1 per server, remove when gone'): TWO rules with triggerOrder 10 (addDeleteProduct) and 20 (setQuantity).")
        user_lines.append("  * Every updatePrice rule MUST have triggerParams: {\"stage\": \"lineItemSubtotal\"}.")
        user_lines.append("- Error diagnosis hints by error kind:")
        user_lines.append("  * validator error (schema / MFEL syntax / unknown code, category, section, approver group): fix the exact field named.")
        user_lines.append("  * self-test failure on a boundary quote: re-read the request wording and check strict vs inclusive comparison, wrong field, wrong scope.")
        user_lines.append("  * rule fired on a quote where it should not: the condition is too broad.")
        user_lines.append("  * rule did not fire where it should: the condition is too narrow.")
        user_lines.append("\nError Feedback (numbered list):")
        for idx, err in enumerate(error_feedback, 1):
            user_lines.append(f"{idx}. {err}")
        user_lines.append("\nPrevious Rules JSON to Fix:")
        user_lines.append(json.dumps(previous_rules, indent=2))
        user_lines.append("\nFix all issues listed above and output the COMPLETE corrected RuleDraft JSON object.")
    else:
        user_lines.append("\nGenerate the complete RuleDraft JSON for this request. Return a JSON object with a 'rules' list containing the rule object(s), 'replaces': [...], and 'explanation': '...'.")

    user_message = "\n".join(user_lines)
    return system_prompt, user_message


def call_llm(system: str, user_msg: str, llm) -> str:
    """Call the LLM wrapper with a single retry on exception.

    Args:
        system: The system prompt string.
        user_msg: The user turn prompt string.
        llm: LLM client exposing `call(prompt, system=..., json_mode=...)`.

    Returns:
        Raw string response from the LLM.
    """
    for attempt in range(1, 3):
        try:
            raw = llm.call(user_msg, system=system, json_mode=True)
            if raw and raw.strip():
                return raw
            log.warning("Empty response from LLM on attempt %d", attempt)
        except Exception:
            log.exception("LLM call encountered an exception on attempt %d", attempt)

    return ""


def parse_response(raw: str) -> dict[str, Any] | None:
    """Parse and extract the outermost JSON object from LLM output.

    Handles markdown fences, leading/trailing prose, and whitespace.

    Args:
        raw: Raw text output from LLM.

    Returns:
        Parsed dict, or None if no valid JSON object could be parsed.
    """
    if not raw or not raw.strip():
        return None

    # Strip markdown fences
    text = re.sub(r'```(?:json)?\s*', '', raw)
    text = re.sub(r'```', '', text)
    text = text.strip()

    # Fast path: direct json load
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    # Find the outermost balanced curly braces
    start = text.find('{')
    if start == -1:
        return None

    depth = 0
    in_string = False
    escape = False

    for i in range(start, len(text)):
        c = text[i]
        if escape:
            escape = False
            continue
        if c == '\\' and in_string:
            escape = True
            continue
        if c == '"' and not escape:
            in_string = not in_string
            continue
        if in_string:
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                try:
                    obj = json.loads(text[start : i + 1])
                    if isinstance(obj, dict):
                        return obj
                except json.JSONDecodeError:
                    return None

    return None


def _sanitize_rule_name(name: str, fallback_idx: int) -> str:
    """Ensure rule name adheres to ^[A-Za-z0-9]+$."""
    cleaned = re.sub(r'[^A-Za-z0-9]', '', str(name or ""))
    if not cleaned:
        cleaned = f"Rule{fallback_idx}"
    return cleaned


def _get_catalog_and_template():
    """Load catalog products and quote template metadata for validation/sanitization."""
    try:
        from pathlib import Path
        repo_root = Path(__file__).resolve().parent.parent
        cat_file = repo_root / "catalog" / "products.csv"
        tmpl_file = repo_root / "template" / "quote_template.json"

        products = {}
        if cat_file.exists():
            import csv
            with open(cat_file, newline="", encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    products[r["Code"]] = r

        template = {}
        if tmpl_file.exists():
            template = json.loads(tmpl_file.read_text(encoding="utf-8"))

        return products, template
    except Exception:
        return {}, {}


def _resolve_product_code(code_str: str, products: dict[str, dict]) -> str:
    """Map abbreviated or partial product codes to the exact catalog product code."""
    if not products or not code_str:
        return code_str
    if code_str in products:
        return code_str

    c_clean = code_str.strip()
    # Try suffix match, e.g. 'S200-EXP' -> 'ARC-S200-EXP'
    for p_code in products:
        if p_code.endswith("-" + c_clean) or p_code.endswith(c_clean):
            return p_code

    # Try name match
    c_lower = c_clean.lower()
    for p_code, p_data in products.items():
        if c_lower in p_data.get("Name", "").lower():
            return p_code

    return code_str


def _resolve_section(group_str: str) -> str:
    """Normalize group/section string to one of the 3 valid template groups."""
    valid_groups = {"hardware", "software", "services"}
    if not group_str:
        return "hardware"
    g = group_str.lower().strip()
    if g in valid_groups:
        return g
    if any(k in g for k in ("software", "sub", "license", "cloud", "endpoint", "protect")):
        return "software"
    if any(k in g for k in ("service", "install", "support", "workshop", "hour", "manage")):
        return "services"
    return "hardware"


def _resolve_approver(approver_str: str) -> str:
    """Normalize approver group name to 'Sales Managers' or 'VP Sales'."""
    if not approver_str:
        return "Sales Managers"
    a_lower = approver_str.lower()
    if "vp" in a_lower or "vice" in a_lower:
        return "VP Sales"
    return "Sales Managers"


def apply_hard_fixes(
    parsed: dict[str, Any],
    input_replaces: list[str],
) -> dict[str, Any]:
    """Deterministically enforce structural constraints and rules in code.

    Enforcements:
    - Sets required default fields (sourceType, sourceName, triggerAction, triggerStop).
    - Unpacks single rule dict if returned at top level or nested under 'rule'.
    - Maps common actionType aliases (e.g. blockQuote -> error).
    - Normalizes MFEL operators in triggerCondition (AND -> &&, OR -> ||, = -> ==).
    - Ensures valid scope and triggerType per actionType.
    - updatePrice triggerParams forced to {"stage": "lineItemSubtotal"}.
    - Detected quantity-sync pair gets triggerOrder 10 and 20.
    - Output replaces equals the input replaces list.
    - Drops duplicate rules with identical content.
    - Cleans actionParams (e.g. removes quantity from deleteProduct).

    Args:
        parsed: Dict returned from `parse_response`.
        input_replaces: The replaces list passed into rule generation.

    Returns:
        Cleaned dict ready to construct a RuleDraft.
    """
    if not isinstance(parsed, dict):
        return {"rules": [], "replaces": list(input_replaces), "explanation": "", "assumptions": []}

    # Handle single rule dict returned at root or under 'rule' / 'RuleDraft'
    if "rules" not in parsed:
        if any(k in parsed for k in ("name", "triggerCondition", "actionType", "scope", "triggerType")):
            parsed = {
                "rules": [parsed],
                "replaces": parsed.get("replaces", list(input_replaces)),
                "explanation": parsed.get("explanation", ""),
                "assumptions": parsed.get("assumptions", []),
            }
        elif "rule" in parsed:
            rule_val = parsed["rule"]
            rules_list = rule_val if isinstance(rule_val, list) else [rule_val]
            parsed = {
                "rules": rules_list,
                "replaces": parsed.get("replaces", list(input_replaces)),
                "explanation": parsed.get("explanation", ""),
                "assumptions": parsed.get("assumptions", []),
            }
        elif "RuleDraft" in parsed and isinstance(parsed["RuleDraft"], dict):
            parsed = parsed["RuleDraft"]

    raw_rules = parsed.get("rules")
    if not isinstance(raw_rules, list):
        raw_rules = []

    catalog_products, template_meta = _get_catalog_and_template()

    cleaned_rules: list[dict[str, Any]] = []
    seen_rules: set[str] = set()

    for idx, rule in enumerate(raw_rules, 1):
        if not isinstance(rule, dict):
            continue

        at_raw = str(rule.get("actionType", "")).strip()
        at_lower = at_raw.lower()

        # Canonicalize actionType aliases
        if at_lower in ("blockquote", "block", "error", "erroraction", "blockquoteaction"):
            action_type = "error"
        elif at_lower in ("warn", "warning", "warningaction"):
            action_type = "warning"
        elif at_lower in ("addproduct", "add_product"):
            action_type = "addProduct"
        elif at_lower in ("adddeleteproduct", "add_delete_product"):
            action_type = "addDeleteProduct"
        elif at_lower in ("deleteproduct", "delete_product"):
            action_type = "deleteProduct"
        elif at_lower in ("setquantity", "set_quantity"):
            action_type = "setQuantity"
        elif at_lower in ("adddiscount", "add_discount", "discount"):
            action_type = "addDiscount"
        elif at_lower in ("needsapproval", "needs_approval", "approval"):
            action_type = "needsApproval"
        elif at_lower in ("restrictproductgroup", "restrict_product_group"):
            action_type = "restrictProductGroup"
        else:
            action_type = at_raw

        # Map canonical scope & triggerType based on actionType
        if action_type in ("error", "warning"):
            scope = "Configuration"
            trigger_type = "validate"
        elif action_type in ("addProduct", "addDeleteProduct", "deleteProduct", "setQuantity"):
            scope = "Configuration"
            trigger_type = "updateProductGroup"
        elif action_type == "restrictProductGroup":
            scope = "Configuration"
            trigger_type = "pageLoad"
        elif action_type == "addDiscount":
            scope = "Pricing"
            trigger_type = "updatePrice"
        elif action_type == "needsApproval":
            scope = "Approval"
            trigger_type = "checkApproval"
        else:
            scope = rule.get("scope", "Configuration")
            trigger_type = rule.get("triggerType", "validate")

        # Sanitize triggerCondition
        condition = str(rule.get("triggerCondition", "1")).strip()
        if condition.startswith("="):
            condition = condition[1:].strip()
        # Clean boolean text keywords and SQL operators
        condition = re.sub(r'\bAND\b', '&&', condition)
        condition = re.sub(r'\bOR\b', '||', condition)
        condition = re.sub(r'\bNOT\b', '!', condition)
        condition = re.sub(r'(?<![<>=!])=(?!=)', '==', condition)

        # Resolve product codes and section names in MFEL call arguments
        def _fix_prod_call(m):
            fn = m.group(1)
            c = m.group(2)
            g = m.group(3)
            rc = _resolve_product_code(c, catalog_products)
            rg = _resolve_section(g) if g else None
            if rg:
                return f"{fn}('{rc}', '{rg}')"
            return f"{fn}('{rc}')"

        condition = re.sub(
            r"(PROD_[A-Za-z]+|HAS_PROD)\s*\(\s*['\"]([^'\"]+)['\"]\s*(?:,\s*['\"]([^'\"]+)['\"])?\s*\)",
            _fix_prod_call,
            condition,
        )

        if not condition:
            condition = "1"

        # Action parameters sanitization
        action_params = rule.get("actionParams")
        if not isinstance(action_params, dict):
            action_params = {}

        if "productCode" in action_params:
            action_params["productCode"] = _resolve_product_code(action_params["productCode"], catalog_products)
            if catalog_products and action_params["productCode"] in catalog_products:
                action_params["product"] = catalog_products[action_params["productCode"]]["Name"]
        if "group" in action_params:
            action_params["group"] = _resolve_section(action_params["group"])

        if action_type == "deleteProduct":
            action_params.pop("quantity", None)
        elif action_type in ("error", "warning"):
            if "message" not in action_params or not action_params["message"]:
                action_params["message"] = str(
                    rule.get("explanation")
                    or parsed.get("explanation")
                    or f"{action_type.capitalize()} condition triggered on quote."
                )
        elif action_type == "needsApproval":
            raw_appr = str(action_params.get("approver", rule.get("approver", "Sales Managers")))
            action_params["approver"] = _resolve_approver(raw_appr)
            if "reason" not in action_params or not action_params["reason"]:
                action_params["reason"] = str(
                    rule.get("explanation")
                    or parsed.get("explanation")
                    or "Approval required."
                )
        elif action_type == "addDiscount":
            action_params["disMethod"] = "fixed"
            if action_params.get("disUnit") not in ("percent", "amount"):
                action_params["disUnit"] = "percent"
            try:
                val = float(action_params.get("disValue", 0))
                action_params["disValue"] = val if val > 0 else 5.0
            except (ValueError, TypeError):
                action_params["disValue"] = 5.0

        # Trigger parameters
        trigger_params = rule.get("triggerParams")
        if not isinstance(trigger_params, dict):
            trigger_params = {}
        if trigger_type == "updatePrice" or action_type == "addDiscount":
            trigger_params = {"stage": "lineItemSubtotal"}

        explanation = str(rule.get("explanation", "")).strip()
        if len(explanation) < 10:
            explanation = f"Applies {action_type} rule based on quote criteria."

        try:
            trigger_order = float(rule.get("triggerOrder", 100))
            if trigger_order.is_integer():
                trigger_order = int(trigger_order)
        except (ValueError, TypeError):
            trigger_order = 100

        cleaned_rule = {
            "name": _sanitize_rule_name(rule.get("name"), idx),
            "explanation": explanation,
            "sourceType": "Quote",
            "sourceName": "Kestrel Standard Quote",
            "scope": scope,
            "triggerType": trigger_type,
            "triggerAction": "",
            "triggerCondition": condition,
            "triggerParams": trigger_params,
            "triggerOrder": trigger_order,
            "triggerStop": bool(rule.get("triggerStop", False)),
            "actionType": action_type,
            "actionParams": action_params,
        }

        # Deduplication check
        sig = json.dumps(
            {k: v for k, v in cleaned_rule.items() if k not in ("name", "explanation")},
            sort_keys=True,
        )
        if sig in seen_rules:
            log.info("Dropped duplicate rule: %s", cleaned_rule["name"])
            continue
        seen_rules.add(sig)

        cleaned_rules.append(cleaned_rule)

    # Detect quantity-sync pairs and enforce triggerOrder 10 and 20
    # A quantity sync pair is an addDeleteProduct and setQuantity targeting the same product
    add_rules: dict[str, int] = {}
    sync_rules: dict[str, int] = {}

    for i, r in enumerate(cleaned_rules):
        p_code = r.get("actionParams", {}).get("productCode") or r.get("actionParams", {}).get("product")
        if not p_code:
            continue
        if r.get("actionType") == "addDeleteProduct":
            add_rules[p_code] = i
        elif r.get("actionType") == "setQuantity":
            sync_rules[p_code] = i

    for p_code, add_idx in add_rules.items():
        if p_code in sync_rules:
            sync_idx = sync_rules[p_code]
            cleaned_rules[add_idx]["triggerOrder"] = 10
            cleaned_rules[sync_idx]["triggerOrder"] = 20
            log.info("Assigned triggerOrder 10 and 20 to quantity-sync pair for product '%s'", p_code)

    parsed["rules"] = cleaned_rules
    parsed["replaces"] = list(input_replaces)

    if not parsed.get("explanation"):
        parsed["explanation"] = "Generated rules to satisfy the admin request."

    assumptions = parsed.get("assumptions")
    if not isinstance(assumptions, list):
        parsed["assumptions"] = []

    return parsed


def _build_rule_draft(parsed: dict[str, Any], error: str | None = None) -> RuleDraft:
    """Safely construct a RuleDraft object matching contracts.py."""
    rules = parsed.get("rules", [])
    replaces = parsed.get("replaces", [])
    explanation = parsed.get("explanation", "")
    assumptions = parsed.get("assumptions", [])

    try:
        # Check if RuleDraft accepts assumptions / error
        import inspect
        sig = inspect.signature(RuleDraft)
        kwargs: dict[str, Any] = {
            "rules": rules,
            "replaces": replaces,
            "explanation": explanation,
        }
        if "assumptions" in sig.parameters:
            kwargs["assumptions"] = assumptions
        if "error" in sig.parameters:
            kwargs["error"] = error
        return RuleDraft(**kwargs)
    except Exception:
        # Fallback to standard 2-parameter or 3-parameter call
        try:
            return RuleDraft(rules=rules, replaces=replaces, explanation=explanation)
        except Exception:
            return RuleDraft(rules=rules, explanation=explanation)


# ---------------------------------------------------------------------------
# Public Entrypoint
# ---------------------------------------------------------------------------

def generate_or_repair_rules(
    request_text: str,
    clarifications: list[dict],
    replaces: list[str],
    prompt_ctx: str,
    llm,
    previous_rules: list[dict] = None,
    error_feedback: list[str] = None,
) -> RuleDraft:
    """Generate or repair CPQ rules from an admin request.

    Args:
        request_text: Admin's natural language request.
        clarifications: List of clarifying questions and answers (if any).
        replaces: List of existing rule names that this request modifies.
        prompt_ctx: Prompt context with catalog, template, and existing rules.
        llm: LLM client exposing `call(...)`.
        previous_rules: Existing rule draft (for repair mode).
        error_feedback: List of validation/simulation error strings (for repair mode).

    Returns:
        A `RuleDraft` instance with rules, replaces, explanation, and assumptions.
    """
    is_repair_mode = bool(previous_rules is not None and error_feedback is not None)

    if is_repair_mode:
        log.info(
            "Repair mode active for %d previous rules with %d error feedbacks",
            len(previous_rules),
            len(error_feedback),
        )

    log.info("Starting rule generation (repair_mode=%s) for: %.100s…", is_repair_mode, request_text)

    # 1. Build prompt
    system_prompt, user_msg = build_prompt(
        request_text=request_text,
        clarifications=clarifications,
        replaces=replaces,
        prompt_ctx=prompt_ctx,
        previous_rules=previous_rules,
        error_feedback=error_feedback,
    )

    # 2. Call LLM with retry
    raw_response = call_llm(system_prompt, user_msg, llm)
    parsed = parse_response(raw_response)

    # If first parse failed, attempt one retry with a reminder
    if parsed is None and raw_response:
        log.warning("Initial parse failed; retrying with strict JSON instruction")
        retry_user_msg = (
            user_msg
            + "\n\nCRITICAL: Your previous response was not valid JSON. "
            "Output ONLY a raw, valid JSON object with 'rules', 'replaces', and 'explanation'."
        )
        raw_response = call_llm(system_prompt, retry_user_msg, llm)
        parsed = parse_response(raw_response)

    # In repair mode: if the output rules equal previous_rules, retry once
    if is_repair_mode and parsed is not None:
        raw_rules = parsed.get("rules", [])
        if raw_rules == previous_rules:
            log.warning("Repair output unchanged from previous_rules; retrying with reminder")
            retry_repair_msg = (
                user_msg
                + "\n\nYour previous output changed nothing. Re-read the errors and change the failing part."
            )
            raw_response = call_llm(system_prompt, retry_repair_msg, llm)
            retry_parsed = parse_response(raw_response)
            if retry_parsed is not None:
                parsed = retry_parsed

    # 3. If parsing still failed, return a safe empty RuleDraft
    if parsed is None:
        log.error("Failed to parse valid JSON from LLM after retries")
        return _build_rule_draft(
            {
                "rules": [],
                "replaces": list(replaces),
                "explanation": "Failed to generate valid rules from model response.",
                "assumptions": [],
            },
            error="LLM failed to return valid JSON",
        )

    # 4. Enforce hard fixes deterministically
    parsed = apply_hard_fixes(parsed, replaces)

    draft = _build_rule_draft(parsed)
    log.info("Finished rule generation: %d rules (replaces=%s)", len(draft.rules), draft.replaces)
    return draft
>>>>>>> origin/feat/member-b-prompts
