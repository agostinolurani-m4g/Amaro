---
paths:
  - "apps/web/app/gestionale/ai.py"
  - "apps/web/app/gestionale/**"
  - "apps/lupo-ammaro/server/**"
---
# Funzioni AI (Claude API)

- SDK ufficiale `anthropic` (Python) / `@anthropic-ai/sdk` (Node). Mai client OpenAI-compatibili o HTTP grezzo.
- Modello da config (`AI_MODEL`, default `claude-opus-5-5`); niente date-suffix nei model id.
- Thinking adattivo (`thinking={"type": "adaptive"}`), sforzo con `output_config.effort` (`low` per classificazioni, `medium` per testi e assistente). Niente `budget_tokens`, `temperature`, prefill, `tool_choice` forzato.
- Fallback sui rifiuti: beta `server-side-fallback-2026-07-01` + `fallbacks="default"`; controllare sempre `stop_reason` (`refusal`, `tool_use`, `pause_turn`) prima di leggere il contenuto.
- JSON strutturato con `output_config.format` (json_schema, `additionalProperties: false`).
- Errori: catena `AuthenticationError` → `RateLimitError` → `BadRequestError` → `APIStatusError` → `APIConnectionError`, messaggi utente in italiano.
- Privacy: inviare a Claude solo i dati necessari alla richiesta; strumenti dell'assistente in sola lettura.
- Ogni funzione AI ha un fallback senza chiave; i test mockano `ai._create`, mai chiamate reali.
