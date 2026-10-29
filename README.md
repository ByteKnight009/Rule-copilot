# Mobileforce AI Internship Challenge: Rule Copilot starter kit

**Confidential.** This kit describes Mobileforce platform internals and is provided under the challenge terms. Don't publish it, or your repository, while the challenge is running. All company, product, and price data in it is fictional.

## The task in one paragraph

Build an assistant that turns a CPQ administrator's plain-English requests into correct, tested quoting rules. For each request it returns new or replacement rules (asking a clarifying question first when needed), or a plain explanation of why the request can't or needn't be done. The kit's simulator runs rules against quotes, so your assistant can prove its rules behave as asked before it answers. See the challenge brief for goals, deliverables, and scoring.

## Quick start

```bash
pip install jsonschema
python -m rulesim validate dev/gold/R07.json                 # validate a response's rules
python -m rulesim run --rules dev/gold/R07.json \
       --quote <a quote JSON file>                          # run a quote through existing rules + these
python -m rulesim score --responses dev/gold --set dev       # the gold responses score 35/35
```

## What's in the kit

```
README.md                           This file
spec/
  01_requests_and_responses.md      Request, clarification, and response formats; batch mode; scoring
  02_rules_json.md                  Rule structure, trigger and action types, evaluation order
  03_mfel_subset.md                 Expression language: grammar, operators, functions, variables
  04_simulator.md                   Simulator CLI and API, quote and outcome formats, the simulation contract
  rules.schema.json                 JSON Schema for a rule
  response.schema.json              JSON Schema for a response
catalog/
  products.csv                      57 products (Mobileforce product CSV format)
  price_book_kestrel_list_2026.csv  The list price book, and price_books.json naming it
  category_tree.txt                 Every valid category path
template/
  quote_template.json               The Kestrel Standard Quote: sections, approver groups, 7 existing rules
rulesim/                            The simulator, validator, and scorer (Python package)
dev/                                The development set
  requests.json                     25 admin requests
  clarifications.json               The admin's answers to clarifying questions
  gold/                             One correct response per request
  tests/                            67 test quotes with expected outcomes, by request
```

## The business

Kestrel Systems is a fictional IT reseller. It sells Arcadia servers and storage, Brightline networking gear, Halcyon security and backup software, and its own installation, professional, and managed services. Every quote has three sections: `hardware`, `software`, and `services`. Read `catalog/products.csv` and `template/quote_template.json` before you start; the existing rules show the format and conventions in practice.

## Using the development set

- `dev/gold/` holds one correct response per request. Your rules don't need the same names, structure, or wording; they are scored on behavior.
- Each gold response's `selfTests` shows the kind of testing we expect your assistant to do: boundaries, the case that should *not* fire, and stale lines that should be removed or resized.
- Don't hard-code anything from the development set. The hidden set uses the same catalog and template with new requests, new ambiguities, and new test quotes.

## Questions

Send questions to the challenge contact listed in the brief. Answers are shared with all teams.
