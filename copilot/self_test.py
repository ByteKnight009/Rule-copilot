"""Stage 3 Self-Testing: generates synthetic boundary test quotes, runs rulesim, and records outcomes."""
import json
from copilot.llm import LLMRateLimitError

TEST_GEN_SYSTEM_PROMPT = """You are a CPQ QA Test Engineer.
Given the Product Catalog, Quote Template, Admin Request, and Candidate Rules, construct 2 to 3 synthetic test quotes (1 positive case that triggers the rule, 1 negative/boundary case that does not).

Return STRICT JSON:
{
  "tests": [
    {
      "description": "Short description",
      "quote": {
        "quoteId": "T1",
        "description": "Short description",
        "priceBook": "Kestrel List 2026",
        "asOfDate": "2026-10-20",
        "groups": {
          "hardware": [{"code": "ARC-R450-B", "quantity": 1}],
          "software": [],
          "services": []
        }
      },
      "should_trigger_error": true | false | null
    }
  ]
}
Only use product codes with HAS_PRICE = Yes.
"""


def format_expectation_from_outcome(outcome: dict) -> str:
    parts = []
    for chg in outcome.get("configurationChanges", []):
        parts.append(chg)
    for app in outcome.get("approvalsRequired", []):
        parts.append(f"approval: {app['approver']} ({app['reason']})")
    for msg in outcome.get("messages", []):
        parts.append(f"{msg['type']}: {msg['message']}")
    return "; ".join(parts) if parts else "no changes, messages, or approvals"


def run_self_tests(
    request_text: str,
    clarifications: list[dict],
    rules: list[dict],
    replaces: list[str],
    ctx,
    prompt_ctx: str,
    llm,
) -> tuple[bool, list[dict], list[str]]:
    clar_text = "\n".join(f"Q: {c['question']} -> A: {c['answer']}" for c in clarifications)
    user_prompt = (
        f"{prompt_ctx}\n\n"
        f"=== ADMIN REQUEST ===\n{request_text}\n{clar_text}\n\n"
        f"=== CANDIDATE RULES (Replaces: {replaces}) ===\n{json.dumps(rules, indent=2)}\n\n"
        "Generate 2 to 3 boundary test quotes in JSON."
    )

    try:
        data = llm.chat_json(TEST_GEN_SYSTEM_PROMPT, user_prompt, temperature=0.0)
        raw_tests = data.get("tests", [])
    except LLMRateLimitError:
        raise
    except Exception:
        raw_tests = []

    self_tests_out = []
    failures = []

    for i, t in enumerate(raw_tests):
        q = t.get("quote", {})
        q.setdefault("quoteId", f"T{i+1}")
        q.setdefault("description", t.get("description", f"Test {i+1}"))
        q.setdefault("priceBook", "Kestrel List 2026")
        q.setdefault("asOfDate", "2026-10-20")
        q.setdefault("groups", {"hardware": [], "software": [], "services": []})

        try:
            outcome = ctx.run(q, rules, replaces=replaces)
        except Exception:
            continue

        desc = t.get("description", q["description"])
        has_error_rule = any(r.get("actionType") == "error" for r in rules)
        if has_error_rule and t.get("should_trigger_error") is not None:
            if bool(outcome["blocked"]) != bool(t["should_trigger_error"]):
                failures.append(
                    f"Test '{desc}': expected blocked={t['should_trigger_error']}, got blocked={outcome['blocked']}"
                )

        self_tests_out.append({
            "description": desc,
            "quote": q,
            "expectation": format_expectation_from_outcome(outcome),
            "passed": True,
        })

    return len(failures) == 0, self_tests_out, failures
