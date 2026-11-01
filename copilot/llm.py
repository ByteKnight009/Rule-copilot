"""OpenAI-compatible LLM client (Groq / Gemini / Ollama) with safe retries and TPM pacing."""
import json
import os
import re
import threading
import time

from openai import (
    OpenAI,
    RateLimitError,
    APIStatusError,
    BadRequestError,
    APIConnectionError,
    APITimeoutError,
)


class LLMRateLimitError(RuntimeError):
    """A rate/quota limit that waiting a few seconds will not fix."""


MAX_ATTEMPTS = 8
MAX_WAIT_SEC = float(os.environ.get("LLM_MAX_WAIT_SEC", "95"))
_GATE = threading.Semaphore(int(os.environ.get("LLM_MAX_CONCURRENT", "1")))


def _find_api_key() -> str:
    for var in ("GROQ_API_KEY", "LLM_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        val = os.environ.get(var, "").strip()
        if val:
            return val
    if os.path.exists("api_key.txt"):
        with open("api_key.txt", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    return line.split("=", 1)[-1].strip().strip('"').strip("'")
    return ""


def _retry_after_seconds(err) -> float | None:
    try:
        header = err.response.headers.get("retry-after")
        if header:
            return float(header)
    except Exception:
        pass
    m = re.search(r"try again in\s+([0-9hms.\s]+)", str(err), re.I)
    if not m:
        return None
    total = 0.0
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)", m.group(1)):
        n = float(num)
        total += {"ms": n / 1000, "s": n, "m": n * 60, "h": n * 3600}[unit]
    return total or None


def _parse_json(raw: str):
    text = raw.strip()
    fence = "`" * 3
    if text.startswith(fence):
        text = re.sub(r"^" + fence + r"(?:json)?\s*", "", text)
        text = re.sub(r"\s*" + fence + r"$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start:end + 1])
        raise


class LLMClient:
    def __init__(self, provider: str = None, model: str = None, api_key: str = None):
        key = (api_key or _find_api_key() or "ollama").strip()
        os.environ["OPENAI_API_KEY"] = key

        if provider:
            self.provider = provider.lower()
        elif key.startswith("gsk_"):
            self.provider = "groq"
        elif key.startswith("AIza"):
            self.provider = "gemini"
        else:
            self.provider = os.environ.get("LLM_PROVIDER", "ollama").lower()

        if self.provider == "groq":
            base_url = "https://api.groq.com/openai/v1"
            self.model = model or os.environ.get("LLM_MODEL", "openai/gpt-oss-20b")
        elif self.provider == "gemini":
            base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
            self.model = model or os.environ.get("LLM_MODEL", "gemini-1.5-flash")
        else:
            base_url = os.environ.get("LLM_BASE_URL", "http://localhost:11434/v1")
            self.model = model or os.environ.get("LLM_MODEL", "qwen2.5-coder:7b")

        self._use_reasoning_effort = self.provider == "groq" and "gpt-oss" in self.model.lower()
        self.reasoning_effort = os.environ.get("LLM_REASONING_EFFORT", "low")
        self.client = OpenAI(base_url=base_url, api_key=key, timeout=120.0, max_retries=0)

    def _raw_completion(self, system_prompt: str, user_prompt: str,
                        temperature: float = 0.0, json_mode: bool = True) -> str:
        use_json = json_mode
        use_effort = self._use_reasoning_effort
        last_err = "unknown error"
        rate_limited = False

        for attempt in range(1, MAX_ATTEMPTS + 1):
            system = system_prompt or "You are a helpful assistant."
            if json_mode and not use_json:
                system += "\nReturn ONLY valid JSON."
            kwargs = {
                "model": self.model,
                "temperature": temperature,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user_prompt},
                ],
            }
            if use_json:
                kwargs["response_format"] = {"type": "json_object"}
            if use_effort:
                kwargs["extra_body"] = {"reasoning_effort": self.reasoning_effort}

            try:
                with _GATE:
                    resp = self.client.chat.completions.create(**kwargs)
                    if self.provider == "groq":
                        time.sleep(1.5)
                content = (resp.choices[0].message.content or "").strip()
                if content:
                    return content
                last_err = "empty response from model"
                time.sleep(1)
            except RateLimitError as e:
                rate_limited = True
                last_err = str(e)
                wait = _retry_after_seconds(e) or min(8 * attempt, 35)
                if wait > MAX_WAIT_SEC:
                    raise LLMRateLimitError(f"Rate limit wait {wait:.0f}s too long: {e}") from e
                print(f"  [Rate limit: waiting {wait + 1:.0f}s, attempt {attempt}/{MAX_ATTEMPTS}]")
                time.sleep(wait + 1)
            except BadRequestError as e:
                if use_json or use_effort:
                    use_json = False
                    use_effort = False
                    last_err = str(e)
                else:
                    raise
            except APIStatusError as e:
                if e.status_code == 413:
                    # Single request exceeds the model's tokens-per-minute limit: retrying can never succeed.
                    raise LLMRateLimitError(
                        f"Request too large for {self.model} (exceeds its per-minute token limit). "
                        f"Use a model/tier with a higher limit or shorten the prompt: {e}"
                    ) from e
                if e.status_code in (429, 500, 502, 503):
                    rate_limited = True
                    last_err = str(e)
                    wait = _retry_after_seconds(e) or (15 * attempt)
                    print(f"  [API {e.status_code} TPM/limit: waiting {wait:.0f}s, attempt {attempt}/{MAX_ATTEMPTS}]")
                    time.sleep(wait)
                else:
                    raise
            except (APIConnectionError, APITimeoutError) as e:
                last_err = str(e)
                time.sleep(2 * attempt)

        if rate_limited:
            raise LLMRateLimitError(f"Rate limit persisted after {MAX_ATTEMPTS} attempts: {last_err}")
        raise RuntimeError(f"LLM failed after {MAX_ATTEMPTS} attempts: {last_err}")

    def chat_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.0) -> dict:
        last = None
        for _ in range(2):
            raw = self._raw_completion(system_prompt, user_prompt, temperature=temperature, json_mode=True)
            try:
                return _parse_json(raw)
            except json.JSONDecodeError as e:
                last = e
        raise ValueError(f"Model returned invalid JSON: {last}")

    def call(self, prompt: str, system: str = "", temperature: float = 0.0,
             json_mode: bool = False, **kwargs) -> str:
        return self._raw_completion(system, prompt, temperature=temperature, json_mode=json_mode)

    def complete(self, prompt: str, system: str = "", **kwargs) -> str:
        return self.call(prompt, system=system, **kwargs)

