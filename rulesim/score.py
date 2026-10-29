"""Scorer for Rule Copilot responses. The same code scores the hidden set."""
import json
import os

from .engine import compare, load_json, validate_rules

POINTS = {"behavior": 20, "outcome": 6, "clarification": 4, "validity": 5}


def _schema_errors(resp):
    try:
        import jsonschema
    except ImportError:
        return []
    schema = load_json(os.path.join(os.path.dirname(__file__), "schemas", "response.schema.json"))
    return [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(resp)]


def score(responses_dir, set_dir, ctx):
    requests = load_json(os.path.join(set_dir, "requests.json"))
    clar = load_json(os.path.join(set_dir, "clarifications.json"))
    ambiguous = {a["requestId"] for a in clar["answers"]}
    existing = [r["name"] for r in ctx.existing_rules()]
    rows = []
    for req in requests:
        rid = req["id"]
        gold = load_json(os.path.join(set_dir, "gold", f"{rid}.json"))
        tests_path = os.path.join(set_dir, "tests", f"{rid}.json")
        cases = load_json(tests_path)["cases"] if os.path.exists(tests_path) else []
        row = {"requestId": rid, "goldOutcome": gold["outcome"], "notes": []}
        try:
            resp = load_json(os.path.join(responses_dir, f"{rid}.json"))
        except Exception as e:  # noqa: BLE001
            row.update(valid=False, outcome=False, clarification=False, behavior=False if cases else None,
                       notes=[f"missing or unreadable response: {e}"])
            rows.append(row)
            continue
        errs = _schema_errors(resp)
        rules = resp.get("rules", []) if isinstance(resp.get("rules"), list) else []
        replaces = resp.get("replaces", []) if isinstance(resp.get("replaces"), list) else []
        bad_replaces = [n for n in replaces if n not in existing]
        errs += validate_rules(rules, ctx, existing_names=[n for n in existing if n not in replaces]) if rules else []
        errs += [f"replaces unknown rule {n}" for n in bad_replaces]
        row["valid"] = not errs
        row["notes"] += errs[:10]
        row["outcome"] = resp.get("outcome") == gold["outcome"] and sorted(replaces) == sorted(gold["replaces"])
        asked = bool(resp.get("clarifications"))
        row["clarification"] = asked == (rid in ambiguous)
        if not row["clarification"]:
            row["notes"].append("asked a question that wasn't needed" if asked else "should have asked a clarifying question")
        if cases:
            ok = row["valid"] and resp.get("outcome") == "rules"
            row["cases"] = []
            for c in cases:
                if not ok:
                    row["cases"].append({"id": c["id"], "pass": False})
                    continue
                try:
                    got = ctx.run(c["quote"], rules, replaces)
                    chk = compare(got, c["expected"])
                    row["cases"].append({"id": c["id"], "pass": all(chk.values()),
                                         "failed": [k for k, v in chk.items() if not v]})
                except Exception as e:  # noqa: BLE001
                    row["cases"].append({"id": c["id"], "pass": False, "error": f"{type(e).__name__}: {e}"})
            row["behavior"] = all(c["pass"] for c in row["cases"])
        else:
            row["behavior"] = None
        rows.append(row)

    n = len(rows)
    with_tests = [r for r in rows if r["behavior"] is not None]
    frac = {
        "behavior": sum(bool(r["behavior"]) for r in with_tests) / len(with_tests) if with_tests else 0,
        "outcome": sum(r["outcome"] for r in rows) / n,
        "clarification": sum(r["clarification"] for r in rows) / n,
        "validity": sum(r["valid"] for r in rows) / n,
    }
    pts = {k: round(POINTS[k] * frac[k], 2) for k in POINTS}
    pts["total_35"] = round(sum(pts.values()), 2)
    return {"requests": rows, "fractions": frac, "points": pts}


def print_report(rep):
    for r in rep["requests"]:
        marks = []
        for k in ("valid", "outcome", "clarification", "behavior"):
            v = r.get(k)
            marks.append(f"{k}:{'-' if v is None else ('ok' if v else 'FAIL')}")
        line = f"{r['requestId']:>4}  " + "  ".join(marks)
        failed = [c["id"] for c in r.get("cases", []) if not c["pass"]]
        if failed:
            line += f"  failed cases: {', '.join(failed)}"
        print(line)
        for note in r["notes"][:3]:
            print(f"        {note}")
    f = rep["fractions"]
    print(f"\nBehavior {f['behavior']:.0%} | outcome {f['outcome']:.0%} | clarification {f['clarification']:.0%} "
          f"| validity {f['validity']:.0%}")
    print("Points:", json.dumps(rep["points"]))
