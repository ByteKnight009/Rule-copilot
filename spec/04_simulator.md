# Spec 04: The simulator

`rulesim` runs quotes through rules exactly as the scorer does, so your assistant can test its own rules before answering. It needs Python 3.10+ and `jsonschema` (`pip install jsonschema`). Run it from the kit root.

## Command line

```
python -m rulesim validate RULES.json
python -m rulesim run --rules RULES.json --quote QUOTE.json [--replaces NAME ...]
python -m rulesim score --responses DIR --set dev [--json report.json]
```

- `validate` checks a list of rules, or a response file's rules: schema, MFEL syntax, functions and arguments, variables, product codes, categories, sections, approver groups, and name clashes with existing rules. It prints each problem, or `OK`.
- `run` runs one quote through the template's existing rules, minus any `--replaces`, plus the given rules, and prints the outcome. Given a response file, it uses the file's `replaces`.
- `score` scores a folder of responses against a request set, as in Spec 01.

## Python API

```python
from rulesim import Context, validate_rules

ctx = Context()                                   # loads catalog/ and template/ from the kit
existing = [r["name"] for r in ctx.existing_rules()]
errors = validate_rules(my_rules, ctx, existing_names=[n for n in existing if n not in replaces])
outcome = ctx.run(quote, my_rules, replaces=replaces)
outcome["lines"], outcome["messages"], outcome["approvalsRequired"]
```

`ctx.codes` maps product code to catalog row, `ctx.categories` is the set of valid category paths, `ctx.groups` the section names, and `ctx.approvers` the approver groups.

## Quote format

```json
{
  "quoteId": "T1",
  "description": "What this quote tests",
  "priceBook": "Kestrel List 2026",
  "asOfDate": "2026-10-20",
  "groups": {
    "hardware": [{"code": "ARC-R450-B", "quantity": 3}],
    "software": [{"code": "HAL-SEP-1Y", "quantity": 60, "userDiscount": 10, "userDiscountType": "percent"}],
    "services": []
  }
}
```

- Every code must have an untagged, active entry in the price book; products without a price (`Has Price` = `No`) can't be quoted.
- `userDiscount` and `userDiscountType` are the seller's discount on that line; absent means 0.
- Quantities should respect each product's `Qty Min` and `Qty Step` from `catalog/products.csv`.

## The simulation contract

Apply these steps in order. Within a step, rules run in ascending `triggerOrder`.

1. **Configuration.** Run every `updateProductGroup` rule once. Evaluate its condition against the quote as it stands at that moment, then apply its action:
    - `addProduct` / `addDeleteProduct`: if the condition is true and the product isn't in the group, add it with the evaluated `quantity` (default 1) and no seller discount.
    - `addDeleteProduct`: if the condition is false and the product is in the group, remove it.
    - `deleteProduct`: if the condition is true, remove the product from the group.
    - `setQuantity`: if the condition is true and the product is in the group, set its quantity to the evaluated `quantity`.
2. **List prices.** For each line, find the price book entry for its code and compute the line's list total using the entry's method, tiers, Fixed Price, and Min. Price (the list price book in `catalog/`).
3. **Pricing rules.** Set each line's system total to its list total. Then, for each `updatePrice` rule and each line, evaluate the condition with that line's fields bound; if true, apply `addDiscount` to the line's system total (`percent`: × (1 − value/100); `amount`: − value).
4. **Seller discounts.** Net total = system total × (1 − userDiscount/100) for `percent`, or system total − userDiscount for `amount`.
5. **Approval.** Run every `checkApproval` rule; each one whose condition is true adds a required approval.
6. **Validation.** Run every `validate` rule; each one whose condition is true adds its message. The quote is blocked if any `error` message is present.

`pageLoad` rules are not part of the cycle and don't affect expected outcomes.

All money is rounded to cents (half up) after each step that produces a money value.

## Outcome format

```json
{
  "quoteId": "T1",
  "configurationChanges": ["added KS-INST-SRV x3 to services"],
  "lines": {"hardware": [{"code": "ARC-R450-B", "name": "Arcadia R450 2U Rack Server", "quantity": 3.0,
                          "userDiscountPct": 0.0, "listTotal": 23700.0, "systemTotal": 23700.0, "netTotal": 23700.0}],
            "software": [], "services": ["..."]},
  "groupSubtotals": {"hardware": {"list": 23700.0, "net": 23700.0}, "...": "..."},
  "quoteListTotal": 25650.0,
  "quoteNetTotal": 25650.0,
  "messages": [{"type": "warning", "message": "..."}],
  "blocked": false,
  "approvalsRequired": [{"approver": "Sales Managers", "reason": "..."}],
  "rulesFired": ["AddServerInstall", "SyncServerInstallQty", "ServersWithoutBackup"]
}
```

## Test cases (`dev/tests/<requestId>.json`)

Each file lists the development test quotes for one request, with the expected outcome of each under the gold response:

```json
{"requestId": "R01", "cases": [{"id": "R01-a", "description": "...", "quote": {"...": "..."}, "expected": {"...": "..."}}]}
```

Requests with outcome `unsupported` or `already_covered` have no test cases. The hidden set has its own test quotes, built the same way; don't tune your rules to the development quotes.

## How outcomes are compared

Your rules don't need the same names, order, or wording as the gold rules. Each test quote is run through the existing rules minus your `replaces`, plus your `rules`, and the result is compared with the expected outcome on behavior:

| Compared | How |
| --- | --- |
| Final lines | Same set of product codes in each section, with the same quantities |
| Line totals | `listTotal`, `systemTotal`, and `netTotal` equal to the cent |
| Messages | Same number of `error` and of `warning` messages; message wording is not compared |
| Blocked | Same value |
| Approvals | Same set of approver groups |

`configurationChanges` and `rulesFired` are there to help you debug; they are not compared.
