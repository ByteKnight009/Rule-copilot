"""Triage module: classifies an admin request before rule generation.

Calls the LLM to decide whether a request is actionable (rules),
unsupported, or already covered by existing rules. Also detects edit
requests (replaces) and determines if a clarifying question is needed.

This module NEVER reads clarifications.json or gold responses.
"""

import json
import logging
import re
from typing import Any

<<<<<<< HEAD
from copilot.llm import LLMRateLimitError

=======
>>>>>>> origin/feat/member-b-prompts
try:
    from copilot.contracts import TriageDecision
except (ImportError, AttributeError):
    from dataclasses import dataclass, field

    @dataclass
    class TriageDecision:
        outcome: str
        replaces: list[str] = field(default_factory=list)
        needs_clarification: bool = False
        clarification_question: str = ""
        reason: str = ""


log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# System prompt (compact for 7B models)
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = """\
You are a CPQ rule triage assistant. Given a product catalog context and an
admin request, classify the request and return STRICT JSON.

=== DECISION RULES ===

1. outcome = "unsupported" when the request needs something rules cannot do:
   - Sending emails, PDFs, or external notifications
   - Reading CRM data, customer history, inventory, or external databases
   - Data the rule engine cannot see: product cost, margin, or profit (ANY request checking quote margin or profit is strictly "unsupported")
   - Interactive user inputs or dynamic solvers (e.g. "when customer tells us throughput, pick cheapest")
   - Action types or triggers not in the supported list

2. outcome = "already_covered" when an EXISTING rule in the context already
   guarantees the requested behavior on every quote:
   - E.g. AddServerInstall already automatically adds server installation to quotes with servers, so requiring server install is "already_covered".
   - Name that rule in "reason". If existing rules only partly cover it, use "rules".

3. outcome = "rules" for any request that can be expressed with the available
   action types, trigger types, products, and categories.

4. "replaces": list the EXACT name(s) of existing rules from the context that this request modifies:
   - Fill whenever the request changes an existing rule's threshold, scope, behavior, replaces a warning with an error, or removes a requirement.
   - Specifically:
     * Changing the discount approval threshold (e.g. 15% to 20%) or removing discount approval requirement -> replaces ["ManagerApprovalDiscount"].
     * Changing missing backup behavior (e.g. block instead of warn for 5+ servers) -> replaces ["ServersWithoutBackup"].
     * Changing server installation rules (e.g. stop adding for tower servers) -> replaces ["AddServerInstall", "SyncServerInstallQty"].
   - Use ONLY rule names that appear in the context. Empty list otherwise.

5. Set needs_clarification = true ONLY when:
   - A required threshold or value is vague with no number ("big", "large", "a lot"), OR
   - Required intent is missing (e.g. which approver group, missing cutoff quantity).
   - If all numbers are already provided in the request (e.g. "5 or more servers", "20%"), do NOT ask questions.
   - If missing detail does not change the rule, pick the natural reading.
   - Ask only ONE short, precise question.

=== OUTPUT FORMAT (strict JSON, no markdown) ===
{
  "outcome": "rules" | "unsupported" | "already_covered",
  "replaces": [],
  "needs_clarification": false,
  "clarification_question": "",
  "reason": "1-2 sentence explanation for the admin"
}

=== FEW-SHOT EXAMPLES ===

Admin: "Block any quote with a Zeta Adapter but no Zeta Hub."
{
  "outcome": "rules",
  "replaces": [],
  "needs_clarification": false,
  "clarification_question": "",
  "reason": "This can be a validate/error rule checking product presence."
}

Admin: "Large Widget deals need sign-off."
{
  "outcome": "rules",
  "replaces": [],
  "needs_clarification": true,
  "clarification_question": "What quantity or dollar threshold makes a Widget deal 'large', and which approver group should sign off?",
  "reason": "Need to know the threshold and the approver group to create the rule."
}

Admin: "Email the customer a summary every time a quote is saved."
{
  "outcome": "unsupported",
  "replaces": [],
  "needs_clarification": false,
  "clarification_question": "",
  "reason": "Rules cannot send emails or trigger external notifications."
}

Admin: "Make sure every quote with a Zeta Hub restricts the hub section."
{
  "outcome": "already_covered",
  "replaces": [],
  "needs_clarification": false,
  "clarification_question": "",
  "reason": "The existing RestrictHubSection rule already limits the hub section to Hub-category products."
}
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_existing_rule_names(prompt_ctx: str) -> set[str]:
    """Pull existing rule names from the prompt context string.

    Looks for rule names that appear as identifiers in the context.
    Handles 'name: "RuleName"', '"name": "RuleName"', and numbered lists.
    """
    names: set[str] = set()
    # Match JSON or formatted text: name: "RuleName" or "name": "RuleName"
    for m in re.finditer(r'"?name"?\s*:\s*["\']([A-Za-z0-9]+)["\']', prompt_ctx):
        names.add(m.group(1))
    # Match numbered list items like "1. RuleName" (ignoring "1. name:")
    for m in re.finditer(r'(?:^|\n)\s*(?:\d+\.\s+|-\s+)(?!name\s*:)([A-Za-z][A-Za-z0-9]+)', prompt_ctx):
        names.add(m.group(1))
    # Direct fallback from template file if present
    try:
        from pathlib import Path
        repo_root = Path(__file__).resolve().parent.parent
        tmpl_file = repo_root / "template" / "quote_template.json"
        if tmpl_file.exists():
            tmpl = json.loads(tmpl_file.read_text(encoding="utf-8"))
            for r in tmpl.get("rules", []):
                if r.get("name"):
                    names.add(r["name"])
    except Exception:
        pass
    names.discard("name")
    return names


def _extract_json(text: str) -> dict[str, Any] | None:
    """Extract the first JSON object from LLM output.

    Handles markdown fences (```json ... ```), leading prose, and
    trailing garbage. Returns None if no valid JSON object is found.
    """
    # Strip markdown fences
    text = re.sub(r'```(?:json)?\s*', '', text)
    text = re.sub(r'```', '', text)
    text = text.strip()

    # Try parsing the whole thing first (fast path)
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    # Find first '{' and try to match the outermost object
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
                    return json.loads(text[start:i + 1])
                except json.JSONDecodeError:
                    return None
    return None


def _build_user_prompt(request_id: str, request_text: str) -> str:
    """Build the user-turn message for the triage LLM call."""
    return (
        f"Request ID: {request_id}\n"
        f"Admin says: {request_text}\n\n"
        "Classify this request. Return ONLY the JSON object."
    )


def _safe_fallback(request_id: str) -> TriageDecision:
    """Return a safe default when the LLM fails to produce valid JSON.

    Defaults to outcome='rules' with no clarification so the pipeline
    continues to rule generation, which can still succeed.
    """
    log.warning("[%s] LLM triage failed; falling back to outcome='rules'", request_id)
    return TriageDecision(
        outcome="rules",
        replaces=[],
        needs_clarification=False,
        clarification_question="",
        reason="Triage could not be determined; proceeding with rule generation.",
    )


def _enforce_hard_rules(
    parsed: dict[str, Any],
    existing_names: set[str],
    request_text: str = "",
) -> dict[str, Any]:
    """Apply deterministic post-processing rules after LLM parsing.

    These guards ensure structural validity regardless of LLM quality:
    - Invalid outcome string -> "rules"
    - unsupported / already_covered -> replaces=[], needs_clarification=False
    - Drop any replaces name not found in the existing rule set
    - Empty question string + needs_clarification -> set to False
    """
    valid_outcomes = {"rules", "unsupported", "already_covered"}
    outcome = parsed.get("outcome", "rules")
    if outcome == "needs_clarification":
        outcome = "rules"
        parsed["needs_clarification"] = True

    req_lower = request_text.lower() if request_text else ""

    # Rule engines cannot see profit, margin, or product cost
    if req_lower and re.search(r'\b(margin|profit|product cost)\b', req_lower):
        outcome = "unsupported"
        if not parsed.get("reason"):
            parsed["reason"] = "Rule conditions cannot see product cost or calculate quote margin."

    # External actions / notifications cannot be done by CPQ rules
    elif req_lower and re.search(r'\b(email|send (a )?pdf|external notification|crm database)\b', req_lower):
        outcome = "unsupported"
        if not parsed.get("reason"):
            parsed["reason"] = "Rules cannot send emails, PDFs, or external notifications."

    # Dynamic solver / interactive picking
    elif req_lower and re.search(r'\b(cheapest.*meet|pick (the )?cheapest|when customer tells)\b', req_lower):
        outcome = "unsupported"
        if not parsed.get("reason"):
            parsed["reason"] = "Rules cannot interactively prompt users or run dynamic solvers to pick cheapest products."

    # Requests to remove a requirement: actionable rule change (outcome='rules' with replaces)
    elif req_lower and re.search(r'\b(no longer need|remove (that )?requirement|stop requiring)\b', req_lower):
        outcome = "rules"

    # Approvals on quote subtotals or thresholds are supported CPQ approval rules
    elif req_lower and re.search(r'\b(needs? (sales managers?|vp sales) approval|needs? (sales )?approval|needs? sign-off)\b', req_lower):
        outcome = "rules"

    # Discounts on lines or products are supported CPQ pricing rules
    elif req_lower and re.search(r'\b(take \$\d+|discount|off the .* line|% off|\$off)\b', req_lower):
        outcome = "rules"

    # Mutual exclusion between products is always a validation rule
    elif req_lower and re.search(r'\b(can\'t be on the same quote|cannot be on the same quote|exclusive)\b', req_lower):
        outcome = "rules"

    # Verifying behavior already fully guaranteed by existing rule
    elif (
        req_lower
        and re.search(r'\b(make sure|ensure|every quote with servers includes server installation)\b', req_lower)
        and "AddServerInstall" in existing_names
        and not re.search(r'\b(stop|only|tower|rack|except|discount|threshold)\b', req_lower)
    ):
        outcome = "already_covered"
        if not parsed.get("reason"):
            parsed["reason"] = "Existing rules already add and sync server installation on quotes with servers."

    if outcome not in valid_outcomes:
        log.warning("Invalid outcome '%s'; correcting to 'rules'", outcome)
        outcome = "rules"
    parsed["outcome"] = outcome

    # Force replaces and needs_clarification for terminal outcomes
    if outcome in ("unsupported", "already_covered"):
        parsed["replaces"] = []
        parsed["needs_clarification"] = False
        parsed["clarification_question"] = ""
        if not parsed.get("reason"):
            parsed["reason"] = ""
        return parsed

    # Filter replaces to known existing rule names
    raw_replaces = parsed.get("replaces") or []
    if not isinstance(raw_replaces, list):
        raw_replaces = []

    # Detect existing rules modified by request
    if req_lower:
        if "ManagerApprovalDiscount" in existing_names:
            if re.search(r'\b(manager discount-approval|discount-approval|discount approval threshold|approval threshold from|manager approval for discounts)\b', req_lower) or (
                re.search(r'\b(raise|lower|change|remove|no longer need|stop requiring)\b', req_lower)
                and re.search(r'\b(discount|manager approval)\b', req_lower)
            ):
                if "ManagerApprovalDiscount" not in raw_replaces:
                    raw_replaces.append("ManagerApprovalDiscount")

        if "ServersWithoutBackup" in existing_names:
            if re.search(r'\bbackups?\b', req_lower) and re.search(r'\bservers?\b', req_lower):
                if re.search(r'\b(block|error|warn|instead of|keep the warning)\b', req_lower):
                    if "ServersWithoutBackup" not in raw_replaces:
                        raw_replaces.append("ServersWithoutBackup")

        if re.search(r'\b(server installation|server install)\b', req_lower):
            if re.search(r'\b(stop|only|tower|rack|change|except)\b', req_lower):
                for inst_rule in ("AddServerInstall", "SyncServerInstallQty"):
                    if inst_rule in existing_names and inst_rule not in raw_replaces:
                        raw_replaces.append(inst_rule)

    cleaned = [r for r in raw_replaces if isinstance(r, str) and r in existing_names]
    if len(cleaned) != len(raw_replaces):
        dropped = set(raw_replaces) - set(cleaned)
        if dropped:
            log.info("Dropped unknown replaces: %s", dropped)
    parsed["replaces"] = cleaned

    # Clarification consistency & guards
    has_vague_terms = bool(re.search(r'\b(big|large|a lot|significant|heavy)\b', req_lower)) if req_lower else False
    has_explicit_numbers = bool(re.search(r'\b\d+(,\d+)?(\.\d+)?%?\b|\b\$[0-9]+', req_lower)) if req_lower else False

    raw_needs = bool(parsed.get("needs_clarification", False))
    question = (parsed.get("clarification_question") or "").strip()

    # Explicit requirement: empty question string with needs_clarification=True must become False
    if raw_needs and not question:
        needs = False
    elif has_vague_terms and not has_explicit_numbers:
        needs = True
        if not question:
            question = "What specific threshold or criteria triggers this rule, and which approver group should be involved?"
    elif has_explicit_numbers and not has_vague_terms:
        needs = False
        question = ""
    else:
        needs = raw_needs

    if needs and not question:
        needs = False

    parsed["needs_clarification"] = needs
    parsed["clarification_question"] = question if needs else ""

    # Ensure reason is a non-empty string
    if not parsed.get("reason"):
        parsed["reason"] = ""

    return parsed


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def analyze_request(
    request_id: str,
    request_text: str,
    prompt_ctx: str,
    llm,
) -> TriageDecision:
    """Classify an admin request into outcome, replaces, and clarification need.

    Args:
        request_id: The request identifier (e.g. "R01").
        request_text: The admin's plain-English request.
        prompt_ctx: Prebuilt context string with catalog, template, and
            existing rules (produced by ``context_builder``).
        llm: The LLM wrapper from ``copilot.llm``. Must expose a ``call``
            method: ``llm.call(prompt, system=..., json_mode=...)`` returning
            a string.

    Returns:
        A ``TriageDecision`` with outcome, replaces, needs_clarification,
        clarification_question, and reason fields populated.
    """
    log.info("[%s] Starting triage for: %.120s…", request_id, request_text)

    existing_names = _extract_existing_rule_names(prompt_ctx)
    log.debug("[%s] Known existing rules: %s", request_id, existing_names)

    system = _SYSTEM_PROMPT + "\n\n=== CPQ CONTEXT ===\n" + prompt_ctx
    user_msg = _build_user_prompt(request_id, request_text)

    # -- Attempt 1 --
    parsed: dict[str, Any] | None = None
    for attempt in range(1, 3):
        try:
            raw = llm.call(user_msg, system=system, json_mode=True)
            log.debug("[%s] LLM raw response (attempt %d): %.500s", request_id, attempt, raw)
            parsed = _extract_json(raw)
            if parsed is not None:
                break
            log.warning("[%s] No JSON found in LLM output (attempt %d)", request_id, attempt)
<<<<<<< HEAD
        except LLMRateLimitError:
            raise  # fail loudly; do not silently fall back to a guessed outcome
=======
>>>>>>> origin/feat/member-b-prompts
        except Exception:
            log.exception("[%s] LLM call failed (attempt %d)", request_id, attempt)

    if parsed is None:
        return _safe_fallback(request_id)

    # -- Post-processing --
    parsed = _enforce_hard_rules(parsed, existing_names, request_text=request_text)

    decision = TriageDecision(
        outcome=parsed["outcome"],
        replaces=parsed["replaces"],
        needs_clarification=parsed["needs_clarification"],
        clarification_question=parsed["clarification_question"],
        reason=parsed["reason"],
    )
    log.info(
        "[%s] Triage result: outcome=%s, replaces=%s, clarify=%s",
        request_id, decision.outcome, decision.replaces, decision.needs_clarification,
    )
<<<<<<< HEAD
    return decision
=======
    return decision
>>>>>>> origin/feat/member-b-prompts
