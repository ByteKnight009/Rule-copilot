"""Evaluation script for triage module against dev/requests.json and dev/gold/*.json.

This script:
1. Loads dev/requests.json and calls analyze_request() using the real LLM.
2. Compares predictions ONLY against dev/gold/*.json (never seen by the LLM).
3. Evaluates outcome, replaces, and clarification decisions.
4. Outputs a formatted table and summary metrics.
5. Saves results to eval/triage_results.json.
6. Does NOT load dev/clarifications.json.
"""

import json
import logging
import os
import sys
from pathlib import Path

# Add repo root to sys.path
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from openai import OpenAI
from copilot.triage import analyze_request

logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)


class RealLLM:
    def __init__(self, model: str = None, base_url: str = None, api_key: str = None, timeout: float = 60.0):
        self.base_url = base_url or os.environ.get("LLM_BASE_URL") or "http://127.0.0.1:11434/v1"
        self.api_key = api_key or os.environ.get("LLM_API_KEY") or "ollama"
        self.model = model or os.environ.get("LLM_MODEL") or "llama3.2:latest"
        self.timeout = timeout
        self.client = OpenAI(base_url=self.base_url, api_key=self.api_key)

    def call(self, prompt: str, *, system: str = "", json_mode: bool = False) -> str:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        kwargs = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.0,
            "timeout": self.timeout,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        resp = self.client.chat.completions.create(**kwargs)
        return resp.choices[0].message.content or ""


def load_prompt_context(repo_root: Path) -> str:
    """Builds prompt context from template and catalog metadata."""
    template_path = repo_root / "template" / "quote_template.json"
    with open(template_path, "r", encoding="utf-8") as f:
        template = json.load(f)

    lines = [
        f"Quote Template: {template.get('quoteTemplate', 'Kestrel Standard Quote')}",
        "Product Groups (Sections): " + ", ".join(g["name"] for g in template.get("productGroups", [])),
        "Approver Groups: " + ", ".join(template.get("approverGroups", [])),
        "\nExisting Template Rules:",
    ]
    for idx, rule in enumerate(template.get("rules", []), 1):
        lines.append(
            f"{idx}. name: \"{rule['name']}\", scope: {rule.get('scope')}, triggerType: {rule.get('triggerType')}, "
            f"actionType: {rule.get('actionType')}, explanation: {rule.get('explanation')}"
        )

    cat_path = repo_root / "catalog" / "category_tree.txt"
    if cat_path.exists():
        with open(cat_path, "r", encoding="utf-8") as f:
            cats = [line.strip() for line in f if line.strip()]
        lines.append("\nValid Categories (sample):\n" + "\n".join(cats[:25]))

    return "\n".join(lines)


def main():
    repo_root = Path(__file__).resolve().parent.parent
    requests_path = repo_root / "dev" / "requests.json"
    gold_dir = repo_root / "dev" / "gold"
    eval_out_path = repo_root / "eval" / "triage_results.json"

    with open(requests_path, "r", encoding="utf-8") as f:
        requests = json.load(f)

    prompt_ctx = load_prompt_context(repo_root)
    llm = RealLLM()

    print(f"Running triage evaluation on {len(requests)} requests...")
    print(f"Using model: {llm.model} at {llm.base_url}\n")

    results = []
    correct_outcomes = 0
    correct_replaces = 0
    unnecessary_questions = 0
    missed_questions = 0
    total_pass = 0

    for item in requests:
        req_id = item["id"]
        req_text = item["request"]

        # 1. Run LLM triage without seeing gold response
        decision = analyze_request(req_id, req_text, prompt_ctx, llm)

        # 2. Load gold response ONLY for comparison
        gold_path = gold_dir / f"{req_id}.json"
        if not gold_path.exists():
            continue
        with open(gold_path, "r", encoding="utf-8") as gf:
            gold = json.load(gf)

        gold_outcome = gold["outcome"]
        gold_replaces = gold.get("replaces", [])
        gold_asked = len(gold.get("clarifications", [])) > 0

        outcome_match = (decision.outcome == gold_outcome)
        replaces_match = (set(decision.replaces) == set(gold_replaces))
        asked_match = (decision.needs_clarification == gold_asked)

        if outcome_match:
            correct_outcomes += 1
        if replaces_match:
            correct_replaces += 1
        if decision.needs_clarification and not gold_asked:
            unnecessary_questions += 1
        if not decision.needs_clarification and gold_asked:
            missed_questions += 1

        overall_pass = outcome_match and replaces_match and asked_match
        if overall_pass:
            total_pass += 1

        results.append({
            "id": req_id,
            "request": req_text,
            "predicted_outcome": decision.outcome,
            "gold_outcome": gold_outcome,
            "outcome_match": outcome_match,
            "predicted_replaces": decision.replaces,
            "gold_replaces": gold_replaces,
            "replaces_match": replaces_match,
            "predicted_asked": decision.needs_clarification,
            "predicted_question": decision.clarification_question,
            "gold_asked": gold_asked,
            "asked_match": asked_match,
            "reason": decision.reason,
            "pass": overall_pass,
        })

    # Print table
    header = f"{'ID':<4} | {'Predicted':<15} | {'Gold':<15} | {'Replaces':<9} | {'Asked?':<6} | {'Gold Asked?':<11} | {'Status'}"
    print(header)
    print("-" * len(header))
    for r in results:
        repl_str = "MATCH" if r["replaces_match"] else "MISMATCH"
        asked_str = "YES" if r["predicted_asked"] else "NO"
        gold_asked_str = "YES" if r["gold_asked"] else "NO"
        status_str = "PASS" if r["pass"] else "FAIL"
        print(
            f"{r['id']:<4} | {r['predicted_outcome']:<15} | {r['gold_outcome']:<15} | "
            f"{repl_str:<9} | {asked_str:<6} | {gold_asked_str:<11} | {status_str}"
        )

    total = len(results)
    outcome_acc = (correct_outcomes / total) * 100 if total else 0
    replaces_acc = (correct_replaces / total) * 100 if total else 0
    overall_acc = (total_pass / total) * 100 if total else 0

    print("\n" + "=" * 60)
    print("TRIAGE EVALUATION SUMMARY")
    print("=" * 60)
    print(f"Total Requests Evaluated:  {total}")
    print(f"Outcome Accuracy:          {correct_outcomes}/{total} ({outcome_acc:.1f}%)")
    print(f"Replaces Accuracy:         {correct_replaces}/{total} ({replaces_acc:.1f}%)")
    print(f"Unnecessary Questions:     {unnecessary_questions}")
    print(f"Missed Questions:          {missed_questions}")
    print(f"Overall Exact Pass:        {total_pass}/{total} ({overall_acc:.1f}%)")
    print("=" * 60)

    # Save to eval/triage_results.json
    eval_out_path.parent.mkdir(parents=True, exist_ok=True)
    output_data = {
        "metrics": {
            "total_requests": total,
            "outcome_accuracy_pct": round(outcome_acc, 2),
            "replaces_accuracy_pct": round(replaces_acc, 2),
            "unnecessary_questions": unnecessary_questions,
            "missed_questions": missed_questions,
            "exact_pass_count": total_pass,
            "exact_pass_pct": round(overall_acc, 2),
        },
        "details": results,
    }
    with open(eval_out_path, "w", encoding="utf-8") as f:
        json.dump(output_data, f, indent=2)
    print(f"\nDetailed results saved to {eval_out_path}")


if __name__ == "__main__":
    main()
