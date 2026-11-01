# User Guide: Mobileforce Rule Copilot

Mobileforce Rule Copilot translates plain-English CPQ administration requests into validated, simulator-tested Mobileforce Expression Language (MFEL) rules for the **Kestrel Standard Quote** template.

## 1. How an Admin Uses the Assistant

### A. Interactive Mode
Launch interactive mode from the repository root:
```powershell
python -m copilot --interactive
```
1. Type any plain-English rule request at the `Admin Request (or 'exit'):` prompt.
2. **Clarifications:** If a request is ambiguous (e.g., missing a threshold or approver group), the assistant asks a clarifying question and waits for your answer.
3. **Early Exits:** If a request is already handled by an existing template rule, it returns `already_covered`. If it cannot be expressed in the CPQ rule engine (e.g., emailing PDFs or checking profit margins), it returns `unsupported`.
4. **Rule Generation & Self-Testing:** For actionable requests, the assistant generates the rule(s), marks replaced rules in `replaces`, validates against `rulesim`, runs synthetic boundary test quotes (`selfTests`), and outputs the verified JSON.

### B. Batch Mode
Process a batch of requests using a clarifications file:
```powershell
python -m copilot --requests dev/requests.json --clarifications dev/clarifications.json --out responses
```

## 2. Example Interactive Session

```text
PS C:\rule-copilot-kit> python -m copilot --interactive
=== Mobileforce Rule Copilot (Interactive Mode) ===

Admin Request (or 'exit'): Change the discount approval threshold so that manager approval is required for any discount above 20%.

=== Summary ===
Outcome:  rules
Replaces: ManagerApprovalDiscount
  - ManagerApprovalDiscount20 [needsApproval] when (hardware_cpq_list_subtotal + software_cpq_list_subtotal + services_cpq_list_subtotal) > 0 && (hardware_cpq_net_subtotal + software_cpq_net_subtotal + services_cpq_net_subtotal) < 0.8 * (hardware_cpq_list_subtotal + software_cpq_list_subtotal + services_cpq_list_subtotal)
Why:      Replaces the existing ManagerApprovalDiscount rule to raise the approval threshold to 20% of list price.
```
