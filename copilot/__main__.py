"""CLI entrypoint for Batch Mode (with parallel multi-threading) and Interactive Mode."""
import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from rulesim import Context
from rulesim.engine import load_json
from .llm import LLMClient
from .context_builder import build_prompt_context
from .orchestrator import process_request


def main(argv=None):
    ap = argparse.ArgumentParser(prog="copilot", description="Mobileforce Rule Copilot")
    ap.add_argument("--only", nargs="*", help="Only run these request IDs, e.g. --only R01 R02")
    ap.add_argument("--requests", help="Path to requests.json (batch mode)")
    ap.add_argument("--clarifications", help="Path to clarifications.json (batch mode)")
    ap.add_argument("--out", help="Output folder for <requestId>.json responses (batch mode)")
    ap.add_argument("--interactive", action="store_true", help="Run interactive admin CLI session")
    ap.add_argument("--workers", type=int, default=2, help="Number of parallel worker threads (default: 2)")
    ap.add_argument("--skip-existing", action="store_true", help="Skip requests that already have a response file")
    args = ap.parse_args(argv)

    ctx = Context()
    prompt_ctx = build_prompt_context(ctx)

    if args.interactive:
        print("=== Mobileforce Rule Copilot (Interactive Mode) ===")
        llm = LLMClient()
        idx = 1
        while True:
            try:
                req_text = input("\nAdmin Request (or 'exit'): ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not req_text or req_text.lower() in ("exit", "quit"):
                break
            rid = f"R{idx:02d}"
            idx += 1

            def ask_human(question: str) -> str:
                print(f"\n[Copilot Clarifying Question]: {question}")
                return input("Your Answer: ").strip()

            try:
                resp = process_request(rid, req_text, ctx, prompt_ctx, llm, ask_human)
            except KeyboardInterrupt:
                print("\n[Copilot] Cancelled.")
                continue
            except Exception as e:  # keep the session alive on rate limits / API errors
                print(f"\n[Copilot Error] {e}")
                continue

            print("\n=== Summary ===")
            print(f"Outcome:  {resp['outcome']}")
            if resp.get("replaces"):
                print(f"Replaces: {', '.join(resp['replaces'])}")
            for r in resp.get("rules", []):
                print(f"  - {r['name']} [{r['actionType']}] when {r['triggerCondition']}")
            print(f"Why:      {resp.get('explanation', '')}")
            print("\n=== Full JSON ===")
            print(json.dumps(resp, indent=2))
        return 0

    if not (args.requests and args.clarifications and args.out):
        ap.error("Batch mode requires --requests, --clarifications, and --out (or use --interactive)")

    os.makedirs(args.out, exist_ok=True)
    requests = load_json(args.requests)
    if args.only:
        requests = [r for r in requests if r["id"] in set(args.only)]
    clar_data = load_json(args.clarifications)
    clar_map = {a["requestId"]: a["answer"] for a in clar_data.get("answers", [])}
    default_ans = clar_data.get("default", "Use your best judgment and note the assumption.")

    def process_single(req):
        rid = req["id"]
        text = req["request"]
        if args.skip_existing and os.path.exists(os.path.join(args.out, f"{rid}.json")):
            print(f"[Copilot] Skipping {rid} (already done)")
            return rid
        print(f"[Copilot] Processing {rid}...")
        
        # Each thread gets its own LLMClient instance to avoid thread-safety clashes
        thread_llm = LLMClient()

        def ask_oracle(question: str, _rid=rid) -> str:
            return clar_map.get(_rid, default_ans)

        resp = process_request(rid, text, ctx, prompt_ctx, thread_llm, ask_oracle)
        out_path = os.path.join(args.out, f"{rid}.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(resp, f, indent=2)
        print(f"[Copilot] Finished {rid}")
        return rid

    # Run in parallel using thread pool
    print(f"[Copilot] Running {len(requests)} requests using {args.workers} parallel workers...")
    failed = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(process_single, req): req for req in requests}
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as e:
                req = futures[future]
                failed.append(req["id"])
                print(f"[Copilot Error] Request {req['id']} failed: {e}")

    if failed:
        print(f"[Copilot] {len(failed)} request(s) failed: {', '.join(sorted(failed))}")
        print("[Copilot] Fix the cause (e.g. rate limit), then rerun the same command with --skip-existing.")
        return 1
    print(f"[Copilot] All responses written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())