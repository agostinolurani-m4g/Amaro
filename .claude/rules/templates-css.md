---
paths:
  - "apps/web/app/templates/**"
  - "apps/web/app/static/css/**"
  - "apps/web/app/static/js/**"
---
# Template e frontend

- Jinja2 autoescape attivo: non usare `|safe` su testo fornito da utenti o dall'AI. Il markdown dell'AI si rende lato client con l'escape in `gestionale.js`.
- Sito pubblico: `base.html` + `styles.css`. M4G: `m4g_base.html` + `m4g-*.css/js`. Gestionale: `gestionale/base.html` + `gestionale.css`. Non mescolare gli stili.
- `static/lupo/` è una build generata da `apps/lupo-ammaro`: non modificarla a mano.
- Accessibilità: label su ogni input, `aria-current` nella nav, contrasto AA, focus visibile.
