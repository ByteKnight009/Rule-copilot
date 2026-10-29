"""Command line: python -m rulesim {validate,run,score} ... (run from the kit root)."""
import argparse
import json
import sys

from .engine import Context, load_json, validate_rules


def _rules_from(path):
    data = load_json(path)
    if isinstance(data, dict) and "rules" in data:
        return data["rules"], data.get("replaces", [])
    return data, []


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rulesim")
    ap.add_argument("--catalog", help="catalog folder (default: <kit>/catalog)")
    ap.add_argument("--template", help="quote template JSON (default: <kit>/template/quote_template.json)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="validate rules (a list of rules, or a response file)")
    v.add_argument("rules")
    r = sub.add_parser("run", help="run a quote through the template's rules plus yours")
    r.add_argument("--rules", help="a list of rules, or a response file (its 'replaces' is applied)")
    r.add_argument("--replaces", nargs="*", default=None, help="existing rule names to drop")
    r.add_argument("--quote", required=True)
    s = sub.add_parser("score", help="score a folder of responses against a request set")
    s.add_argument("--responses", required=True)
    s.add_argument("--set", default="dev", help="request-set folder containing requests.json, gold/, tests/")
    s.add_argument("--json", help="write the full report here")
    a = ap.parse_args(argv)
    ctx = Context(a.catalog, a.template)

    if a.cmd == "validate":
        rules, _ = _rules_from(a.rules)
        errs = validate_rules(rules, ctx, existing_names=[x["name"] for x in ctx.existing_rules()])
        print("\n".join(errs) if errs else f"OK: {len(rules)} rule(s) valid")
        return 1 if errs else 0
    if a.cmd == "run":
        rules, replaces = _rules_from(a.rules) if a.rules else ([], [])
        if a.replaces is not None:
            replaces = a.replaces
        out = ctx.run(load_json(a.quote), rules, replaces)
        print(json.dumps(out, indent=2))
        return 0
    if a.cmd == "score":
        from .score import score, print_report
        rep = score(a.responses, a.set, ctx)
        if a.json:
            with open(a.json, "w") as f:
                json.dump(rep, f, indent=2)
        print_report(rep)
        return 0


if __name__ == "__main__":
    sys.exit(main())
