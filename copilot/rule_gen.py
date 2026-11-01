"""Rule generation and repair module for MobileForce Rule Copilot."""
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



def parse_response(raw: str) -> dict | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if m:
        try:
            obj = json.loads(m.group(1))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            obj = json.loads(text[start:end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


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
        user_lines.append("\n=== REPAIR MODE INSTRUCTIONS ===")
        for idx, err in enumerate(error_feedback, 1):
            user_lines.append(f"{idx}. {err}")
        user_lines.append("Previous rules JSON:\n" + json.dumps(previous_rules, indent=2))
    user_lines.append("\nReturn JSON object with 'rules', 'replaces', 'explanation', 'assumptions'.")
    return system_prompt, "\n".join(user_lines)


def call_llm(system, user_msg, llm, max_attempts=3):
    for attempt in range(1, max_attempts + 1):
        try:
            if hasattr(llm, "chat_json"):
                result = llm.chat_json(system, user_msg, temperature=0.0)
            else:
                raw = llm.call(user_msg, system=system, json_mode=True)
                result = parse_response(raw) if isinstance(raw, str) else raw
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
    seen_sigs = set()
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

        sig = (at, cond or "1", json.dumps(ap, sort_keys=True))
        if sig in seen_sigs:
            continue
        seen_sigs.add(sig)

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
            cleaned[add_i]["triggerOrder"] = 10
            cleaned[set_map[code]]["triggerOrder"] = 20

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
    max_attempts = 1 if (previous_rules is not None and error_feedback is not None) else 2
    parsed = call_llm(system_prompt, user_msg, llm, max_attempts=max_attempts)
    if parsed is None:
        return _build_rule_draft(
            {"rules": [], "replaces": list(replaces), "explanation": "Failed to generate valid rules after LLM retries."},
            error="LLM call failed or returned invalid JSON",
        )
    names, groups = _catalog_info(prompt_ctx)
    parsed = apply_hard_fixes(parsed, replaces, names, groups)

    if previous_rules is not None and error_feedback is not None and parsed.get("rules") == previous_rules:
        retry_msg = user_msg + "\n\nYour previous output changed nothing. Re-read the errors and change the failing part."
        parsed_retry = call_llm(system_prompt, retry_msg, llm, max_attempts=1)
        if parsed_retry is not None:
            parsed = apply_hard_fixes(parsed_retry, replaces, names, groups)

    return _build_rule_draft(parsed)
