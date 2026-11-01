# Rule Copilot Score Log

| Timestamp | Total (35) | Behavior (20) | Outcome (6) | Clarification (4) | Validity (5) | Notes |
|:---|:---:|:---:|:---:|:---:|:---:|:---|
| 2026-10-30 17:21:08 | 12.36 | 0.00 (0%) | 4.32 (72%) | 3.04 (76%) | 5.00 (100%) | Baseline run with initial triage.py and rule_gen.py |
| 2026-10-30 17:44:46 | 15.95 | 0.95 (5%) | 6.00 (100%) | 4.00 (100%) | 5.00 (100%) | Generic triage normalization, existing rule name extraction fix, and rule_gen root-level unpack |
| 2026-10-31 16:15:00 | 32.14 | 17.14 (86%) | 6.00 (100%) | 4.00 (100%) | 5.00 (100%) | Full end-to-end orchestrator + simulator self-test & repair loop with openai/gpt-oss-20b |

### Detailed Comparison (Progression Across Runs)

#### 1. Baseline Run
- **Validity:** 5.00 / 5.00 (100%)
- **Outcome / Replaces:** 4.32 / 6.00 (72% - 18/25 correct)
  - Mismatches: R03, R18, R21, R22, R23, R24, R25
- **Clarifications:** 3.04 / 4.00 (76% - 19/25 correct)
  - Unnecessary questions: R02, R04, R14, R22
  - Missed questions: R16, R17
- **Behavior:** 0.00 / 20.00 (0%)
- **Total:** 12.36 / 35.00

#### 2. Post-Triage & Schema Normalization
- **Validity:** 5.00 / 5.00 (100%)
- **Outcome / Replaces:** 6.00 / 6.00 (100% - 25/25 correct)
- **Clarifications:** 4.00 / 4.00 (100% - 25/25 correct)
- **Behavior:** 0.95 / 20.00 (5% - R24 pass)
- **Total:** 15.95 / 35.00 (+3.59 points improvement)

#### 3. Final Integrated Pipeline (Orchestrator + Self-Test & Repair Loop)
- **Validity:** 5.00 / 5.00 (100% - 25/25 valid)
- **Outcome / Replaces:** 6.00 / 6.00 (100% - 25/25 exact match)
- **Clarifications:** 4.00 / 4.00 (100% - 0 unnecessary, 0 missed)
- **Behavior:** 17.14 / 20.00 (86% - 18/21 behavioral rule requests passed completely)
  - Passing behavioral requests: R01, R02, R03, R04, R05, R06, R07, R08, R10, R11, R12, R13, R14, R15, R21, R22, R23, R24
  - Non-rule / early-exit requests (100% accurate): R18, R19, R20 (`unsupported`), R25 (`already_covered`)
  - Remaining edge-case behavioral misses: R09 (R09-b, R09-c), R16 (R16-d), R17 (R17-a, R17-c)
- **Total:** **32.14 / 35.00 (91.8%)** (+19.78 points over baseline)
