# Spec 02: Rules JSON

CPQ rules are condition/action pairs: when an event occurs and the rule's condition (an MFEL expression) is true, the rule's action runs. Every rule your assistant returns must validate against `rules.schema.json` and pass `python -m rulesim validate`.

The quote template's existing rules, in `template/quote_template.json`, use this same format. Read them: they are good examples, and new rules run alongside them.

## Challenge conventions

The platform identifies templates, categories, and price books by numeric IDs. You don't have a tenant, so this challenge uses names instead, and Mobileforce maps them to IDs when importing your output:

- `sourceName` holds the quote template's name (the platform uses `sourceId`).
- Categories are referenced by their full path, for example `Hardware/Servers`, both in `restrictProductGroup` and in MFEL category functions. `catalog/category_tree.txt` lists every valid path.
- Approver groups are referenced by name.

## The quote template

`template/quote_template.json` describes the template your rules attach to:

```json
{
  "quoteTemplate": "Kestrel Standard Quote",
  "productGroups": [{"name": "hardware", "label": "Hardware"}, "..."],
  "approverGroups": ["Sales Managers", "VP Sales"],
  "rules": [ { ...the 7 existing rules... } ]
}
```

`productGroups` lists the template's sections. A group's `name` is what rules and MFEL functions use. Approver groups in `needsApproval` must be one of `approverGroups`.

## Rule fields

| Field | Type | Notes |
| --- | --- | --- |
| `name` | string | Required. Letters and digits only, no spaces. Must not reuse the name of an existing rule, unless your response replaces that rule. |
| `explanation` | string | Required. One or two plain-English sentences: what the rule does and when it fires. Written for an admin, not a developer. |
| `sourceType` | string | `Quote` for every rule in this challenge. |
| `sourceName` | string | The quote template name. |
| `scope` | string | `Configuration`, `Pricing`, or `Approval`. |
| `triggerType` | string | See trigger types below. |
| `triggerAction` | string | Name of a user-defined action. Not used in this challenge; use `""`. |
| `triggerCondition` | string | MFEL expression (see Spec 03), **without** a leading `=`. Use `"1"` for a rule that always fires. |
| `triggerParams` | object | Extra trigger parameters; `{}` when none. |
| `triggerOrder` | number | Lower runs first within the same trigger type. |
| `triggerStop` | boolean | If `true`, stops evaluating later rules in the same scope after this one fires. Usually `false`. |
| `actionType` | string | See action types below. |
| `actionParams` | object | Parameters for the action. |

## Trigger types in scope

| `triggerType` | Scope | When it fires |
| --- | --- | --- |
| `pageLoad` | Configuration | When the quote is opened |
| `updateProductGroup` | Configuration | When a product is added to or removed from any section |
| `validate` | Configuration | When the quote is validated, for example before saving or submitting |
| `updatePrice` | Pricing | During price calculation. Requires `triggerParams.stage` (see below) |
| `checkApproval` | Approval | When the quote's approval status is evaluated |

For `updatePrice`, `triggerParams.stage` must be `lineItemSubtotal`. At that stage the condition is evaluated **once per line item**, and the line's own fields (`cpq_code`, `cpq_quantity`, `cpq_list_total_price`) are available in addition to quote-level fields.

## Action types in scope

| `actionType` | Typical trigger | `actionParams` |
| --- | --- | --- |
| `error` | `validate` | `message` (string). Shows the message and blocks the save or submit. |
| `warning` | `validate` | `message` (string). Shows the message; the quote can still be saved. |
| `addProduct` | `updateProductGroup` | `product` (product Name), `productCode`, `group`, optional `quantity`. Adds the product if it isn't already in the group. |
| `addDeleteProduct` | `updateProductGroup` | Same as `addProduct`. Adds the product when the condition is true; removes it when the condition is false. |
| `deleteProduct` | `updateProductGroup` | `product`, `productCode`, `group`. Removes the product. |
| `setQuantity` | `updateProductGroup` | `product`, `productCode`, `group`, `quantity`. Sets the quantity of that product if it's present. |
| `restrictProductGroup` | `pageLoad` | `category` (category path), `group`. Only products in that category or its sub-categories can be added to the group. |
| `addDiscount` | `updatePrice` | `label`, `disUnit` (`percent` or `amount`), `disMethod` (`fixed`), `disValue` (number). Applies the discount to the line being evaluated. |
| `needsApproval` | `checkApproval` | `reason` (string), `approver` (approver group name). Marks the quote as needing that group's approval. |

`product` must equal the product's `Name` and `productCode` its `Code`, both as they appear in `products.csv`.

A `quantity` value is either a number as a string (`"2"`) or a formula: an MFEL expression prefixed with `=`, for example `"=PROD_QTY('X-100', 'devices')"`. Formulas are evaluated against the whole quote.

## Order of evaluation

When a quote changes, rules run in this order. Within each step, rules run in ascending `triggerOrder`.

1. **Configuration:** every `updateProductGroup` rule, once, in order. Each rule sees the changes made by the rules before it, so a rule that adds a product should run before a rule that sets its quantity.
2. **Pricing:** list totals are computed for every line from the price book, then every `updatePrice` rule runs for each line, then seller discounts are applied.
3. **Approval:** every `checkApproval` rule.
4. **Validation:** every `validate` rule. Any `error` blocks the quote.

`pageLoad` rules run when the quote opens and are not part of this cycle. Spec 04 describes the same cycle as the simulator's contract.

## An example (not from the dataset)

An admin says: "Whenever a quote has a Model X printer, add one toner kit per printer, and remove the kit if the printers are removed."

```json
[
  {
    "name": "AddTonerKit",
    "explanation": "Adds a toner kit when the quote has Model X printers, and removes it when they're gone.",
    "sourceType": "Quote", "sourceName": "Example Quote", "scope": "Configuration",
    "triggerType": "updateProductGroup", "triggerAction": "",
    "triggerCondition": "PROD_QTY('PRN-X', 'devices') > 0",
    "triggerParams": {}, "triggerOrder": 10, "triggerStop": false,
    "actionType": "addDeleteProduct",
    "actionParams": {"product": "Model X Toner Kit", "productCode": "TNR-X", "group": "devices",
                     "quantity": "=PROD_QTY('PRN-X', 'devices')"}
  },
  {
    "name": "SyncTonerKitQty",
    "explanation": "Keeps the toner kit quantity equal to the number of Model X printers.",
    "sourceType": "Quote", "sourceName": "Example Quote", "scope": "Configuration",
    "triggerType": "updateProductGroup", "triggerAction": "",
    "triggerCondition": "PROD_QTY('PRN-X', 'devices') > 0",
    "triggerParams": {}, "triggerOrder": 20, "triggerStop": false,
    "actionType": "setQuantity",
    "actionParams": {"product": "Model X Toner Kit", "productCode": "TNR-X", "group": "devices",
                     "quantity": "=PROD_QTY('PRN-X', 'devices')"}
  }
]
```

Why two rules: `addDeleteProduct` sets the quantity only when it adds the product. If the printer quantity later changes, `setQuantity` keeps the kit in step.

## Validity checklist

- Every rule validates against `rules.schema.json`.
- Every condition and formula parses under the grammar in Spec 03 and uses only listed functions with the right number of arguments.
- Every product code, category path, group name, and approver group referenced in a condition or in `actionParams` exists.
- Every rule's `triggerType`, `scope`, and `actionType` form a combination from the tables above.
- Variables used in a condition are available for that trigger type (Spec 03).

`python -m rulesim validate` runs all of these checks.
