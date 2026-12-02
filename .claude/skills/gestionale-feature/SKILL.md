---
name: gestionale-feature
description: Procedura per aggiungere una sezione o una funzione (anche AI) al gestionale ASD in /gestionale — modello, servizio, rotta, template, voce di menu, strumento dell'assistente e test.
---
# Aggiungere una funzione al gestionale

1. **Modello** (se serve persistenza): classe in `apps/web/app/gestionale/models.py`, tabella `gest_<nome>`. La crea `Base.metadata.create_all` all'avvio. Colonne aggiunte dopo → `services.ensure_gestionale_schema`.
2. **Servizio**: funzioni pure in `services.py` (`Session` in, dict/list out). Nessun `Request` qui: devono essere riusabili dall'assistente AI.
3. **Rotta**: in `routes.py`, `dependencies=[Depends(require_admin)]`, rendering con `_render(request, "<file>.html", session, section="<chiave>", ...)`, POST → redirect 303 + `_flash`.
4. **Template**: `templates/gestionale/<file>.html` che estende `gestionale/base.html`; usa le classi `g-card`, `g-grid`, `g-table`, `g-pill`, `g-btn`. Voce di menu nella lista `nav` di `base.html`.
5. **AI (opzionale)**:
   - testo → aggiungi una voce a `ai.WRITING_KINDS` (etichetta, istruzioni, placeholder);
   - dati per l'assistente → nuovo tool in `ai.ASSISTANT_TOOLS` + ramo in `ai._run_tool` (sola lettura!);
   - fallback deterministico se `ai.ai_enabled()` è False.
6. **Dati dell'ASD**: nuovi parametri configurabili → `services.ORG_SETTING_FIELDS` (appaiono da soli in Impostazioni).
7. **Test**: aggiungi casi a `apps/web/tests/test_gestionale.py` (login con `self.login()`, AI mockata con `mock.patch.object(ai, "_create", ...)`), poi skill `web-test`.
8. Aggiorna la tabella moduli in `apps/web/CLAUDE.md` se aggiungi file.
