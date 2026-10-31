"""Stage 1 Triage Router: classifies requests, detects ambiguity, and identifies replaced rules."""
from .contracts import TriageDecision

TRIAGE_SYSTEM_PROMPT = """You are the Triage Router for Mobileforce Rule Copilot.
Given the Quote Template (including its 7 existing rules), the Product Catalog, and an Admin Request, you must classify the request and return a JSON object with these exact keys:

{
  "outcome": "rules" | "unsupported" | "already_covered",
  "needs_clarification": true | false,
  "clarifying_question": "string or null",
  "replaces": ["ExistingRuleName1", ...],
  "explanation": "Plain-English explanation"
}

STRICT CLASSIFICATION RULES:
1. "unsupported":
   Choose "unsupported" when the request asks for data, triggers, or actions that DO NOT EXIST in the CPQ rule engine:
   - Data not on the quote or catalog: e.g., product cost/margin (only list/system/net prices exist), customer throughput requirements, customer credit/history, etc.
   - Actions not supported: e.g., sending emails, generating PDFs, external API calls, or dynamically choosing the "cheapest" product based on external specs not in MFEL.
   - When "outcome" is "unsupported", set "needs_clarification": false, "replaces": [].

2. "already_covered":
   Choose "already_covered" when the 7 existing rules in the template ALREADY guarantee the requested behavior.
   - Example: Existing rules `AddServerInstall` (addDeleteProduct) and `SyncServerInstallQty` (setQuantity) automatically add and sync 1 server installation (`KS-INST-SRV`) per server during the Configuration step (before Validation runs). Thus, a request to "make sure every quote with servers includes server installation" is ALREADY guaranteed by those existing rules!
   - When "outcome" is "already_covered", set "needs_clarification": false, "replaces": [].

3. "needs_clarification" (CRITICAL - Ask ONLY when necessary!):
   Set "needs_clarification": true ONLY when the request is achievable ("outcome": "rules") AND has NOT yet been clarified, AND omits a critical threshold, quantity, discount amount, or approver group using vague words like:
   - "Big [product] deals need sign-off" (What quantity/dollar threshold defines 'big', and which approver group signs off?)
   - "Add project management hours to large deployments" (What defines a 'large deployment' and how many hours should be added?)
   - "Discount services when the customer buys a lot of hardware" (How much hardware is 'a lot' and what discount % or amount applies?)
   DO NOT ask clarifying questions if the request already gives specific numbers/products, or if a natural mapping exists in the catalog (e.g., if there is only one 12TB S200 drive or one memory module in the catalog, do NOT ask which one).
   If "Admin Clarification" is already present in the user prompt, NEVER set "needs_clarification": true again!

4. "replaces" (Edits & Removals):
   When the request modifies or removes behavior controlled by one or more of the 7 existing rules, set "outcome": "rules" and list the exact existing rule `name`(s) in `replaces`:
   - Changing the 15% manager discount approval threshold -> replaces: ["ManagerApprovalDiscount"]
   - Removing manager approval for discounts altogether -> replaces: ["ManagerApprovalDiscount"]
   - Changing the missing Cloud Backup warning on servers (e.g. blocking for >=5 servers while keeping warning for smaller quotes) -> replaces: ["ServersWithoutBackup"]
   - Changing which servers get automatic server installation (e.g. only rack servers instead of all servers) -> replaces: ["AddServerInstall", "SyncServerInstallQty"]
   Otherwise, if adding brand new rules alongside existing ones, set "replaces": [].
"""


def analyze_request(request_id: str, request_text: str, prompt_ctx: str, llm, allow_clarification: bool = True) -> TriageDecision:
    user_prompt = (
        f"{prompt_ctx}\n\n"
        f"=== ADMIN REQUEST ({request_id}) ===\n{request_text}\n\n"
        f"Allow asking clarifying question: {allow_clarification}\n"
        "Return your triage decision as JSON."
    )
    data = llm.chat_json(TRIAGE_SYSTEM_PROMPT, user_prompt, temperature=0.0)
    outcome = data.get("outcome", "rules")
    if outcome not in ("rules", "unsupported", "already_covered"):
        outcome = "rules"

    needs_clar = bool(data.get("needs_clarification", False)) and allow_clarification and (outcome == "rules")
    question = data.get("clarifying_question") if needs_clar else None
    replaces = data.get("replaces", []) if outcome == "rules" else []

    return TriageDecision(
        outcome=outcome,
        needs_clarification=needs_clar,
        clarifying_question=question,
        replaces=replaces if isinstance(replaces, list) else [],
        explanation=data.get("explanation", ""),
    )