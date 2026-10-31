"""LLM abstraction layer supporting Gemini, Groq, OpenAI, and local Ollama."""
import json
import os
import re
import time
from openai import OpenAI

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


class LLMClient:
    def __init__(self, provider: str = None, model: str = None, api_key: str = None):
        if provider:
            self.provider = provider.lower()
        elif os.getenv("LLM_PROVIDER"):
            self.provider = os.getenv("LLM_PROVIDER").lower()
        elif os.getenv("GEMINI_API_KEY"):
            self.provider = "gemini"
        elif os.getenv("GROQ_API_KEY"):
            self.provider = "groq"
        elif os.getenv("OPENAI_API_KEY"):
            self.provider = "openai"
        else:
            self.provider = "ollama"

        if self.provider == "gemini":
            base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
            key = api_key or os.getenv("GEMINI_API_KEY", "")
            self.model = model or os.getenv("LLM_MODEL", "gemini-1.5-flash")
        elif self.provider == "groq":
            base_url = "https://api.groq.com/openai/v1"
            key = api_key or os.getenv("GROQ_API_KEY", "")
            self.model = model or os.getenv("LLM_MODEL", "llama-3.3-70b-versatile")
        elif self.provider == "openai":
            base_url = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
            key = api_key or os.getenv("OPENAI_API_KEY", "")
            self.model = model or os.getenv("LLM_MODEL", "gpt-4o")
        else:
            base_url = os.getenv("LLM_BASE_URL", "http://localhost:11434/v1")
            key = "ollama"
            self.model = model or os.getenv("LLM_MODEL", "qwen2.5-coder:7b")

        self.client = OpenAI(base_url=base_url, api_key=key)

    def chat_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.0) -> dict:
        content = "{}"
        for attempt in range(5):
            try:
                resp = self.client.chat.completions.create(
                    model=self.model,
                    temperature=temperature,
                    response_format={"type": "json_object"},
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                )
                content = resp.choices[0].message.content or "{}"
                break
            except Exception as e:
                err_str = str(e).lower()
                if "429" in err_str or "rate" in err_str or "quota" in err_str:
                    wait_sec = 5 * (attempt + 1)
                    print(f"  [Rate limit hit, waiting {wait_sec}s and retrying...]")
                    time.sleep(wait_sec)
                    continue
                try:
                    resp = self.client.chat.completions.create(
                        model=self.model,
                        temperature=temperature,
                        messages=[
                            {"role": "system", "content": system_prompt + "\nReturn ONLY valid JSON."},
                            {"role": "user", "content": user_prompt},
                        ],
                    )
                    content = resp.choices[0].message.content or "{}"
                    break
                except Exception as inner_e:
                    raise RuntimeError(f"LLM API Error with model {self.model}: {inner_e}") from inner_e

        content = content.strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*", "", content)
            content = re.sub(r"\s*```$", "", content)
        return json.loads(content)