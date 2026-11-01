"""Standalone pipeline runner: triage + rule_gen → response JSONs.

Uses the same interface as copilot/__main__.py but lives in scripts/
so we don't touch Member A's files.  This script:

1. Loads dev/requests.json and dev/clarifications.json.
2. Builds prompt context from template + catalog (like context_builder.py would).
3. Calls triage.analyze_request for each request.
4. If triage says "rules" and a clarification is available, passes it in.
5. Calls rule_gen.generate_or_repair_rules.
6. Runs rulesim validate, and if errors exist, calls repair once.
7. Writes each response to --out/<ID>.json.
"""

import json
import logging
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from openai import OpenAI
from copilot.triage import analyze_request
from copilot.rule_gen import generate_or_repair_rules
from rulesim.engine import Context, validate_rules

logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)


class RealLLM:
    def __init__(self, model=None, base_url=None, api_key=None, timeout=90.0):
        self.base_url = base_url or os.environ.get("LLM_BASE_URL") or "http://127.0.0.1:11434/v1"
        self.api_key = api_key or os.environ.get("LLM_API_KEY") or "ollama"
        self.model = model or os.environ.get("LLM_MODEL") or "llama3.2:latest"
        self.timeout = timeout
        self.client = OpenAI(base_url=self.base_url, api_key=self.api_key)

    def call(self, prompt, *, system="", json_mode=False):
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


def build_prompt_context(repo_root: Path) -> str:
    """Builds prompt context from template and catalog metadata."""
    template = json.loads((repo_root / "template" / "quote_template.json").read_text(encoding="utf-8"))
    catalog_rows = []
    import csv
    with open(repo_root / "catalog" / "products.csv", newline="", encoding="utf-8-sig") as f:
        catalog_rows = list(csv.DictReader(f))

    lines = [
        f"Quote Template: {template.get('quoteTemplate', 'Kestrel Standard Quote')}",
        "Product Groups (Sections): " + ", ".join(g["name"] for g in template.get("productGroups", [])),
        "Approver Groups: " + ", ".join(template.get("approverGroups", [])),
        "\nExisting Template Rules:",
    ]
    for idx, rule in enumerate(template.get("rules", []), 1):
        lines.append(
            f'{idx}. name: "{rule["name"]}", scope: {rule.get("scope")}, '
            f'triggerType: {rule.get("triggerType")}, actionType: {rule.get("actionType")}, '
            f'explanation: {rule.get("explanation")}'
        )

    cat_path = repo_root / "catalog" / "category_tree.txt"
    if cat_path.exists():
        cats = [line.strip() for line in cat_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        lines.append("\nValid Categories:\n" + "\n".join(cats))

    # Add product codes from catalog
    lines.append("\nProduct Catalog (Code | Name | Categories):")
    for r in catalog_rows:
        if not r.get("Parent Product Code"):  # top-level products only
            lines.append(f"  {r['Code']} | {r['Name']} | {r['Categories']}")

    return "\n".join(lines)


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Run triage + rule_gen pipeline")
    ap.add_argument("--requests", default=str(REPO_ROOT / "dev" / "requests.json"))
    ap.add_argument("--clarifications", default=str(REPO_ROOT / "dev" / "clarifications.json"))
    ap.add_argument("--out", default=str(REPO_ROOT / "responses"))
    args = ap.parse_args()

    requests = json.loads(Path(args.requests).read_text(encoding="utf-8"))
    clar_data = json.loads(Path(args.clarifications).read_text(encoding="utf-8"))
    clar_map = {a["requestId"]: a["answer"] for a in clar_data.get("answers", [])}
    default_clar = clar_data.get("default", "Use your best judgment and note the assumption.")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    prompt_ctx = build_prompt_context(REPO_ROOT)
    llm = RealLLM()
    ctx = Context()

    print(f"Running pipeline on {len(requests)} requests...")
    print(f"Using model: {llm.model} at {llm.base_url}\n")

    for item in requests:
        rid = item["id"]
        req_text = item["request"]
        print(f"  [{rid}] {req_text[:80]}...")

        # Step 1: Triage
        decision = analyze_request(rid, req_text, prompt_ctx, llm)
        print(f"    Triage: outcome={decision.outcome}, replaces={decision.replaces}, "
              f"clarify={decision.needs_clarification}")

        # Build response skeleton
        response = {
            "requestId": rid,
            "outcome": decision.outcome,
            "rules": [],
            "replaces": decision.replaces if decision.outcome == "rules" else [],
            "clarifications": [],
            "explanation": decision.reason,
            "selfTests": [],
        }

        if decision.outcome != "rules":
            # Non-rules outcome: write response and continue
            resp_path = out_dir / f"{rid}.json"
            resp_path.write_text(json.dumps(response, indent=2), encoding="utf-8")
            print(f"    -> {decision.outcome}")
            continue

        # Step 2: Prepare clarifications
        clarifications = []
        if decision.needs_clarification:
            # Use clarification answer if available
            if rid in clar_map:
                clarifications = [{"question": decision.clarification_question, "answer": clar_map[rid]}]
            else:
                clarifications = [{"question": decision.clarification_question, "answer": default_clar}]
            response["clarifications"] = clarifications

        # Step 3: Generate rules
        draft = generate_or_repair_rules(
            request_text=req_text,
            clarifications=clarifications,
            replaces=decision.replaces,
            prompt_ctx=prompt_ctx,
            llm=llm,
        )

        response["rules"] = draft.rules
        response["replaces"] = draft.replaces
        response["explanation"] = draft.explanation

        # Step 4: Validate and repair once if needed
        if draft.rules:
            existing_names = [r["name"] for r in ctx.existing_rules() if r["name"] not in set(draft.replaces)]
            errs = validate_rules(draft.rules, ctx, existing_names=existing_names)
            if errs:
                print(f"    Validation errors ({len(errs)}), attempting repair...")
                for e in errs[:3]:
                    print(f"      - {e}")
                repaired = generate_or_repair_rules(
                    request_text=req_text,
                    clarifications=clarifications,
                    replaces=decision.replaces,
                    prompt_ctx=prompt_ctx,
                    llm=llm,
                    previous_rules=draft.rules,
                    error_feedback=errs,
                )
                response["rules"] = repaired.rules
                response["replaces"] = repaired.replaces
                response["explanation"] = repaired.explanation

                # Validate again
                existing_names2 = [r["name"] for r in ctx.existing_rules() if r["name"] not in set(repaired.replaces)]
                errs2 = validate_rules(repaired.rules, ctx, existing_names=existing_names2)
                if errs2:
                    print(f"    Still {len(errs2)} errors after repair")
                else:
                    print(f"    Repair successful!")
            else:
                print(f"    Validation OK: {len(draft.rules)} rule(s)")

        # Write response
        resp_path = out_dir / f"{rid}.json"
        resp_path.write_text(json.dumps(response, indent=2), encoding="utf-8")

    print(f"\nDone. Responses written to {out_dir}/")


if __name__ == "__main__":
    main()
