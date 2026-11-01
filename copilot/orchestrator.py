"""Main pipeline orchestrating Triage -> Clarification -> Rule Generation -> Validation & Self-Test Repair."""
from rulesim import validate_rules
from .triage import analyze_request
from .rule_gen import generate_or_repair_rules
from .self_test import run_self_tests

MAX_REPAIR_ATTEMPTS = 4


def process_request(rid: str, request_text: str, ctx, prompt_ctx: str, llm, ask_oracle) -> dict:
    existing_names = [r["name"] for r in ctx.existing_rules()]
    clarifications = []

    # 1. Stage 1: Triage & Ambiguity Check
    triage = analyze_request(rid, request_text, prompt_ctx, llm)

    if triage.needs_clarification and triage.clarifying_question:
        answer = ask_oracle(triage.clarifying_question)
        clarifications.append({"question": triage.clarifying_question, "answer": answer})

    # 2. Early Exit for Unsupported or Already Covered
    if triage.outcome in ("unsupported", "already_covered"):
        return {
            "requestId": rid,
            "outcome": triage.outcome,
            "rules": [],
            "replaces": [],
            "clarifications": clarifications,
            "explanation": triage.explanation or "This request cannot be fulfilled or is already covered by existing rules.",
            "selfTests": [],
        }

    # 3. Stage 2 & 3: Rule Generation + Deterministic Validator & Simulator Self-Test Loop
    prev_rules = None
    feedback = None
    last_valid_draft = None
    last_valid_tests = []
    sim_repairs = 0  # simulator feedback comes from model-written tests; allow only one repair on it

    for attempt in range(MAX_REPAIR_ATTEMPTS):
        draft = generate_or_repair_rules(
            request_text=request_text,
            clarifications=clarifications,
            replaces=triage.replaces,
            prompt_ctx=prompt_ctx,
            llm=llm,
            previous_rules=prev_rules,
            error_feedback=feedback,
        )
        valid_replaces = [r for r in draft.replaces if r in existing_names]
        active_existing = [n for n in existing_names if n not in valid_replaces]

        # Pure removal case (e.g. R24: rules=[] and replaces=['ManagerApprovalDiscount'])
        if not draft.rules and valid_replaces:
            draft.replaces = valid_replaces
            last_valid_draft = draft
            _, last_valid_tests, _ = run_self_tests(
                request_text, clarifications, [], valid_replaces, ctx, prompt_ctx, llm
            )
            break

        # If model returned empty rules when it wasn't a removal, force retry
        if not draft.rules and not valid_replaces:
            prev_rules = []
            feedback = ["VALIDATOR ERROR: You returned an empty 'rules' list, but this request requires at least one rule."]
            continue

        # Step 3a: Deterministic Validator Check
        val_errors = validate_rules(draft.rules, ctx, existing_names=active_existing)
        if val_errors:
            prev_rules = draft.rules
            feedback = [f"VALIDATOR ERROR: {e}" for e in val_errors]
            continue

        draft.replaces = valid_replaces
        last_valid_draft = draft

        # Step 3b: Simulator Self-Test Check
        passed, self_tests_out, sim_failures = run_self_tests(
            request_text, clarifications, draft.rules, valid_replaces, ctx, prompt_ctx, llm
        )
        last_valid_tests = self_tests_out

        if not passed and sim_repairs < 1 and attempt < MAX_REPAIR_ATTEMPTS - 1:
            sim_repairs += 1
            prev_rules = draft.rules
            feedback = [f"SIMULATOR BEHAVIOR CHECK: {f}" for f in sim_failures]
            continue

        break

    if last_valid_draft is None:
        return {
            "requestId": rid,
            "outcome": "unsupported",
            "rules": [],
            "replaces": [],
            "clarifications": clarifications,
            "explanation": "Request cannot be expressed as a valid rule with the available triggers and data.",
            "selfTests": [],
        }

    return {
        "requestId": rid,
        "outcome": "rules",
        "rules": last_valid_draft.rules,
        "replaces": last_valid_draft.replaces,
        "clarifications": clarifications,
        "explanation": last_valid_draft.explanation,
        "selfTests": last_valid_tests,
    }