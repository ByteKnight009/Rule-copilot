# Mobileforce Rule Copilot

**Confidential.** Built for the Mobileforce AI Internship Challenge.

Mobileforce Rule Copilot translates plain-English CPQ administration requests into deterministic, validated, and simulator-verified Mobileforce Expression Language (MFEL) rules for the **Kestrel Standard Quote** template.

---

## 1. Setup from a Clean Checkout

```powershell
# 1. Install dependencies
python -m pip install -r requirements.txt

# 2. Configure LLM credentials (Groq hosted default)
$env:GROQ_API_KEY="gsk_your_api_key_here"
$env:LLM_MODEL="openai/gpt-oss-20b"
```
*(Alternatively, place your raw Groq API key in `api_key.txt` in the repository root, or see [`docs/developer_guide.md`](docs/developer_guide.md) for OpenAI and local Ollama configuration.)*

---

## 2. Documented Batch Mode Command (Hidden & Dev Set Runner)

Run the following single command from the repository root to process a requests file and clarifications file in batch mode and write one response JSON per request into the output directory:

```powershell
python -m copilot --requests dev/requests.json --clarifications dev/clarifications.json --out responses
```
- For the hidden evaluation set, replace `dev/requests.json`, `dev/clarifications.json`, and `responses` with the target paths.

### Interactive Mode
```powershell
python -m copilot --interactive
```

---

## 3. Evaluation & Testing

### Score Development Set Responses (`32.14 / 35` ? `91.8%`)
```powershell
python -m rulesim score --responses responses --set dev
```

| Metric | Weight | Score | Accuracy |
|:---|:---:|:---:|:---:|
| **Rule Behavior on Test Quotes** | 20 | **17.14** | 86% (18/21 rule requests) |
| **Outcome & Replaced Rules** | 6 | **6.00** | 100% (25/25 requests) |
| **Clarification Precision** | 4 | **4.00** | 100% (0 unnecessary, 0 missed) |
| **Rule Validity** | 5 | **5.00** | 100% (25/25 valid) |
| **Total Score** | **35** | **32.14** | **91.8%** |

### Run Component Unit Tests (`17 passed`)
```powershell
python -m pytest -v
```

---

## 4. Repository Structure & Deliverables

- `copilot/` ? Core assistant package (`__main__.py`, `orchestrator.py`, `triage.py`, `rule_gen.py`, `self_test.py`, `context_builder.py`, `llm.py`, `contracts.py`)
- `responses/` ? Generated development set responses (`R01.json` ? `R25.json`)
- `tests/` ? Component unit tests (`test_triage_b.py`, `test_rule_gen_b.py`)
- `eval/` ? Evaluation score progression (`score_log.md`) and triage evaluation report (`triage_results.json`)
- `docs/design_document.md` ? System Architecture & Design Document
- `docs/user_guide.md` ? End-User Documentation & Example Interactive Session
- `docs/developer_guide.md` ? Developer Setup, Model Configuration & Extensibility Guide
- `docs/contributions.md` ? Team Contributions & Responsibility Breakdown
