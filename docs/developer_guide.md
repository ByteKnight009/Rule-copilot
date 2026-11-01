# Developer Guide: Mobileforce Rule Copilot

## 1. Setup from a Clean Checkout

```powershell
git clone [https://github.com/AdarshanandIITBHU/mobileforce-rule-copilot.git](https://github.com/AdarshanandIITBHU/mobileforce-rule-copilot.git)
cd mobileforce-rule-copilot
python -m pip install -r requirements.txt
```

## 2. Model Configuration (Hosted and Local)

The LLM client (`copilot/llm.py`) supports any OpenAI-compatible API endpoint.

### Hosted API (Groq Default)
```powershell
$env:GROQ_API_KEY="gsk_your_api_key_here"
$env:LLM_MODEL="openai/gpt-oss-20b"
```
Or save your raw API key in `api_key.txt` (UTF-8 without BOM) in the project root.

### Local Model (Ollama)
```powershell
ollama pull qwen2.5-coder:14b
$env:LLM_BASE_URL="[http://127.0.0.1:11434/v1](http://127.0.0.1:11434/v1)"
$env:LLM_API_KEY="ollama"
$env:LLM_MODEL="qwen2.5-coder:14b"
```

## 3. Running Batch Mode, Scorer, and Unit Tests

```powershell
# Batch mode
python -m copilot --requests dev/requests.json --clarifications dev/clarifications.json --out responses

# Dev scorer
python -m rulesim score --responses responses --set dev

# Component unit tests
python -m pytest -v
```

## 4. How to Support a New Action Type

1. **Validator & Simulator (`rulesim/engine.py`):** Add the new `actionType` to allowed `(scope, triggerType)` combinations in `validate_rules()` and implement its execution semantics in the simulator.
2. **Schema & Hard Fixes (`copilot/rule_gen.py`):** Add the mapping to `ACTION_TO_COMBO` and `DEFAULT_ORDER`, and normalize its `actionParams` inside `apply_hard_fixes()`.
3. **Prompting (`copilot/rule_gen.py`):** Document the new `actionType` and its required `actionParams` keys in `_SYSTEM_PROMPT`.
4. **Self-Testing & Unit Tests (`copilot/self_test.py`, `tests/test_rule_gen_b.py`):** Add boundary quote assertions in `self_test.py` and unit tests in `test_rule_gen_b.py`.
