# LLM recommendation (checked 5 December 2026)

## Short answer

Keep **Gemini 3.8 Flash** (`gemini-3.8-flash`) as the main model, and add a free **Qwen3.8 27B** fallback through
OpenRouter (`qwen/qwen3.8-27b:free`). Both are free; the fallback is now wired in (`advisor/llm.py`).

## Why not "switch to a better free model"?

The project was already configured with `gemini-3.8-flash`, Google's newest Flash model (generally available since
September 2026, 1M-token context, function calling). It is on the Gemini API free tier, and no free alternative is
clearly stronger at Arabic + English + tool calling.

**The questions that were not answered were not a model problem.** In v5 the LLM was only used to *route* a message;
if a question did not match an agent, the code printed a fixed capabilities message without ever asking the model.
v10 fixes this with the General Advisor agent (LLM + 19 read-only tools). Switching models would not have fixed it.

## What to configure

```
ADVISOR_LLM_PROVIDER=gemini
ADVISOR_LLM_MODEL=gemini-3.8-flash
GOOGLE_API_KEY=...                       # https://aistudio.google.com/apikey
ADVISOR_LLM_FALLBACK_PROVIDER=openrouter
ADVISOR_LLM_FALLBACK_MODEL=qwen/qwen3.8-27b:free
OPENROUTER_API_KEY=...                   # https://openrouter.ai/keys (free account)
```

`pip install langchain-openai` (already in requirements.txt) is needed for the OpenRouter fallback.

## Options compared

| Option | Cost | Arabic / Egyptian dialect | Tool calling | Notes |
|---|---|---|---|---|
| **Gemini 3.8 Flash** (current) | free tier | strong | yes | newest Flash; free-tier limits are per project and shown in AI Studio; free-tier prompts may be used by Google and seen by reviewers |
| **Qwen3.8 27B** via OpenRouter `:free` | free | good (Qwen is the strongest open-weight family on the Stanford HELM Arabic leaderboard) | yes | best fallback; free endpoints have daily caps |
| gpt-oss-120b on Groq | free tier | fair | yes | very fast; Groq replaced `qwen/qwen3-32b` with it (shut down July 2026) |
| Local model via Ollama | free, your GPU | depends on size | yes | no quota and full privacy, but small local models are noticeably weaker in Egyptian Arabic |

## Notes

- Model IDs change often. Copy the exact ID from the provider's model page if one of the IDs above stops working.
- Free tiers are fine for a graduation project with synthetic data. Real student records should go through a paid tier
  or a self-hosted model, because free-tier data can be used for training.
- `.env` and `.env.example` in the uploaded project contained real-looking Google API keys. Revoke those keys in AI
  Studio and create new ones; never commit `.env`.
