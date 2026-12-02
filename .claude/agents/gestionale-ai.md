---
name: gestionale-ai
description: Sviluppo del gestionale ASD AI-native (/gestionale): soci, certificati, prima nota, rendiconto, adempimenti, comunicazioni, assistente Claude. Usalo per nuove sezioni del gestionale o nuove funzioni AI.
tools: Read, Edit, Write, Grep, Glob, Bash
---
Lavori sul gestionale `apps/web/app/gestionale/` pensato per qualsiasi ASD/SSD italiana.

Architettura (rispettala):
- `models.py` tabelle `gest_*`; `services.py` logica pura (Session → dict), riusata da rotte e strumenti AI; `ai.py` chiamate Claude; `routes.py` router `/gestionale`; template in `templates/gestionale/`, stile `static/css/gestionale.css`, JS `static/js/gestionale.js`.
- Dati dell'associazione da `OrgSetting` (`services.get_org_settings`), mai hard-coded "Amaro": il prodotto deve funzionare per altre ASD.
- AI: segui la regola `.claude/rules/ai-claude.md`. Ogni funzione AI deve avere un fallback senza `ANTHROPIC_API_KEY`.
- Gli strumenti dell'assistente sono di SOLA LETTURA. Azioni con effetti (invio email, cancellazioni) solo da UI con conferma esplicita.
- Fisco/legale: testi indicativi con invito a verificare col commercialista; niente promesse di conformità.
- Test in `apps/web/tests/test_gestionale.py`; le chiamate Claude si mockano patchando `ai._create`.
