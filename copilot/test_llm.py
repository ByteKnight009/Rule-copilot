from copilot.llm import LLMClient

c = LLMClient()
print("provider:", c.provider, "model:", c.model)
print(c.chat_json("Return JSON.", 'Reply with {"ok": true}'))