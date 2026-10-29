# Spec 01: Requests and responses

Your assistant handles one admin request at a time and produces one response file. In interactive mode it talks to a person; in batch mode, which is how it is scored, it reads requests from a file and answers its own clarifying questions from a clarifications file.

## Requests (`requests.json`)

```json
[
  {"id": "R01", "request": "Block any quote that has an S200 expansion shelf but no S200 storage array."},
  {"id": "R02", "request": "..."}
]
```

Each request is independent. It applies to the quote template **as provided**, with its 7 existing rules, not to the results of earlier requests.

## Clarifications (`clarifications.json`)

```json
{
  "default": "Use your best judgment and note the assumption.",
  "answers": [
    {"requestId": "R15", "answer": "More than 500 Mail Shield users on a quote. VP Sales signs off."}
  ]
}
```

In batch mode, when your assistant decides to ask a question about a request, it receives that request's `answer` if one is listed, or the `default` answer otherwise. Your assistant never sees which requests have answers before it decides whether to ask; build the lookup so that the decision comes first. Record every question and the answer used in the response.

A request is listed in `answers` only when it is ambiguous in a way that changes the rules. Asking about any other request receives the default answer and counts against the clarification score.

## Batch command

Your repository must provide one documented command that runs batch mode, of this form:

```
<your command> --requests path/to/requests.json --clarifications path/to/clarifications.json --out path/to/responses/
```

It writes `responses/<requestId>.json` for every request. It may use the kit's `catalog/`, `template/`, and `rulesim/` from their default locations.

## Response format (`<requestId>.json`)

Every response must validate against `response.schema.json`.

| Field | Type | Meaning |
| --- | --- | --- |
| `requestId` | string | The request's `id` |
| `outcome` | string | `rules`: the request is handled by the rules in this response. `unsupported`: it can't be expressed with the available triggers, actions, and data. `already_covered`: the existing rules already guarantee what was asked. |
| `rules` | array | New rules (Spec 02). Empty unless `outcome` is `rules`. |
| `replaces` | string[] | Names of existing template rules this response removes or replaces. Empty unless `outcome` is `rules`. |
| `clarifications` | array | Each question asked and the answer used: `{"question": "...", "answer": "..."}`. Empty if none. |
| `explanation` | string | Plain-English explanation for the admin: what changes, when it applies, any assumption made. For `unsupported` and `already_covered`, why. |
| `selfTests` | array | The test quotes your assistant ran: `{"description", "quote", "expectation", "passed"}`. `quote` uses the format in Spec 04. |

An edit to existing behavior is an `outcome` of `rules` with the old rules in `replaces` and their replacements in `rules`. Removing a requirement entirely is `rules: []` with the removed rule in `replaces`.

## Example (not from the dataset)

Request: "Every Model X printer needs a toner kit; keep the count matched and remove the kits if the printers go."

```json
{
  "requestId": "R99",
  "outcome": "rules",
  "rules": [
    {"name": "AddTonerKit", "...": "see the example in Spec 02"},
    {"name": "SyncTonerKitQty", "...": "see the example in Spec 02"}
  ],
  "replaces": [],
  "clarifications": [],
  "explanation": "Adds one Model X Toner Kit per Model X printer, keeps the kit count equal to the printer count, and removes the kits when the printers are removed.",
  "selfTests": [
    {"description": "Two printers, no kit", "quote": {"...": "..."},
     "expectation": "adds TNR-X x2", "passed": true},
    {"description": "Kits left on a quote with no printers", "quote": {"...": "..."},
     "expectation": "removes TNR-X", "passed": true}
  ]
}
```

## How responses are scored

For each request, the scorer checks:

| Check | Passes when |
| --- | --- |
| Validity | The response matches the schema; every rule passes `rulesim validate`; every name in `replaces` is an existing rule |
| Outcome | `outcome` matches the gold outcome, and `replaces` names the same rules as the gold |
| Clarification | The assistant asked at least one question if and only if the request is listed in `answers` |
| Behavior | For requests with test cases: every hidden test quote, run through the existing rules minus `replaces` plus your `rules`, matches the expected outcome (Spec 04) |

Run `python -m rulesim score --responses <dir> --set dev` to score the development set exactly as the hidden set will be scored. `explanation` and `selfTests` aren't scored automatically; the panel reads them.
