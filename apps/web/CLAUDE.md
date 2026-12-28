# apps/web — sito Amaro + Move for Gaza (FastAPI)

Entry: `app/main.py` (`app = FastAPI`, ~3300 righe: rotte sito principale + mount + router).
Config: `app/config.py` (pydantic settings, tutte da env). DB: `app/database.py` + `app/models.py` (SQLite, schema auto-migrato all'avvio con `ensure_*_schema` in `main.py` e `m4g_common.py`, niente Alembic: nuova colonna → aggiungerla lì).

## Moduli

| File | Ruolo |
|---|---|
| `main.py` | Home, eventi (`/eventi/{slug}`, iscrizione, lista attesa, GPX), merch, calendario, tesseramento (`/tesseramento*`), area soci (`/area-tesserati*`), documenti, mount `/static` e `/lupo` |
| `models.py` | Modelli SQLAlchemy (eventi, merch, soci, documenti, iscrizioni, foto/album, blog, uscite soci, M4G…) |
| `content.py` | Foto e blog: upload foto (Pillow: resize 1600/720 px, via EXIF/GPS) in `UPLOAD_PATH/media`, servite da `/media/{nome}` (solo nomi generati, mai i documenti soci); HTML blog ripulito con `nh3`; pagine `/foto`, `/foto/{slug}`, `/blog`, `/blog/{slug}` |
| `site_content.py` | Testi e pagine del sito modificabili dal gestionale: `DEFAULTS` (chiavi + valori predefiniti), globale Jinja `site` (nome, logo, menu, contatti, quote: società del dominio, cache 30 s), pagine libere `/pagine/{slug}`, pagine di sistema `/associazione` e `/privacy`, `robots.txt`, `sitemap.xml`. Nuovo testo modificabile → chiave in `DEFAULTS` + campo in `gestionale/routes_sito.py` |
| `nexi.py` | Firma payload Nexi/XPay (pagamenti) + verifica MAC esito; `urlpost` opzionale (usato solo dai tesseramenti → `POST /nexi/notifica` in `main.py`) |
| `ocr.py` | Validazione documenti con Google Cloud Vision (REST) |
| `acsi.py` | Excel ACSI + invio email automatico al tesseramento completo |
| `giornata_public.py` | Giornata evento lato sito: opzioni nel modulo iscrizione, pass con QR `/eventi/{slug}/pass/{token}`, cibo online `/eventi/{slug}/cibo` e ordini `/eventi/{slug}/ordine/{token}` (Nexi con verifica MAC) |
| `eventi_public.py` | Eventi lato sito: pagina personale dell'iscritto (paga, "ho pagato", Parto!/traguardo, foto, Strava), "ritrova la tua pagina", `/eventi/{slug}/tempi`, variabili della scheda evento |
| `gestionale/` | **Gestionale multi-società** `/gestionale` (vedi sezione sotto e `docs/GESTIONALE.md`) |
| `admin.py` + `admin_templates/` | `/admin` (sqladmin) = "Database (avanzato)" solo per superadmin: tabelle grezze, tool ACSI e statistiche vecchie. Foto, blog, merch e uscite ora stanno nel gestionale |
| `seed.py` | Dati di esempio al primo avvio |
| `m4g_site.py` | Router pubblico `/m4g/*`: iscrizioni bici/corsa/calcio/ingresso, donazioni, merch, bar, QR, voucher |
| `m4g_admin.py` | Gestione/cassa/ordini M4G |
| `m4g_auth.py` | Accesso protetto da password al sito M4G (`M4G_SITE_PASSWORD`, `M4G_SITE_PUBLIC`) |
| `m4g_config.py` | Contenuti/costanti M4G, `M4G_PUBLIC_HOSTS` (rewrite host move-4-gaza.com) |
| `m4g_common.py`, `m4g_cms.py`, `m4g_mail.py`, `m4g_menu.py`, `m4g_qr.py`, `m4g_share.py` | Helper M4G (CMS, email, menu bar, QR, share) |
| `wattlab_auth.py` | `/api/wattlab/login|me|logout|download/*` — JWT per Lupo Ammaro, solo soci con pagamento ok |
| `wattlab_sync.py` | `GET/PUT /api/wattlab/sync` — bundle calendario/profilo/chat su disco `UPLOAD_PATH/wattlab-sync` |
| `wattlab_strava.py` | OAuth Strava + upload FIT (`/api/wattlab/strava/*`) |
| `wattlab_strava_read.py` + `wattlab_strava_cache.py` | Lettura attività Strava per Lupo Ammaro (`activities`, `activities/{id}` con serie, `athlete`, `changes`, `synced`, `invalidate`), cache su disco in `wattlab-sync/<id>/strava-cache/`; serve lo scope di lettura (`members.strava_scope`), i soci collegati prima devono ricollegare |
| `wattlab_coach.py` | Proxy del coach verso Claude Haiku (`/api/wattlab/coach/*`): limite di chiamate al giorno per socio, `system` fisso in cache + `context` atleta, registro dei token; `health` verifica che la chiave sia accettata; `docs` = fonti web (`wattlab_websearch.py`) |
| `wattlab_leaderboard.py` | Classifica: `POST /api/wattlab/sessions` (sessione al rullo inviata dall'app) e `GET /api/wattlab/leaderboard`, file `wattlab-sync/_club_sessions.json`, solo soci in regola della stessa società |
| `wattlab_download.py` | Risolve installer (`WATTLAB_RELEASES_DIR`, fallback `releases/wattlab/`) |

## Gestionale (`app/gestionale/`)

- Multi-società: modelli con `TenantMixin` (`database.py`) hanno `organization_id`; `tenancy.py` filtra in automatico SELECT, UPDATE e DELETE ORM sulla società attiva (gestionale: quella scelta; sito/API/`/admin`: quella del dominio, default 1 = Amaro) e la assegna alle righe nuove. Fuori da una richiesta (thread, script) NON filtra. Query trasversali: `.execution_options(skip_tenant_filter=True)`; slug unici: `core.unique_slug`.
- `core.py`: `Ctx` (`Depends(get_ctx)`), `ctx.require(permesso)`, `await ctx.form()` (CSRF), `ctx.render/flash/redirect/audit`, helper euro/date/CSV, `NAV`. Permessi e ruoli in `security.py`. `__init__.py`: `ensure_gestionale_schema()` (ALTER all'avvio, società 1, superadmin da `ADMIN_*`) e `setup_gestionale()` (include i `routes_*.py`, importa da solo i `models_*.py`).
- Aree: `routes_soci.py` (+`soci_service.py`: soci, documenti, import CSV, certificati, libro soci, ACSI), `routes_eventi.py` (+`eventi_service.py`: eventi, iscrizioni, pettorali, giorno gara, uscite), `routes_eventi_facili.py` (evento rapido, info e foto, pagamenti; +`eventi_pagamenti.py`: UNICO punto che scrive i pagamenti delle iscrizioni, `eventi_messaggi.py`: testi ed email, `models_eventi.py`), `routes_lista.py` (+`lista_service.py`, `static/gestionale/lista.js`: lista staff da telefono), `routes_contabilita.py` (+`contabilita.py`, `models_contabilita.py`: prima nota, sync pagamenti online, rendiconto Mod. D, ricevute), `routes_comunicazioni.py` (+`segmenti.py`, `models_comunicazioni.py`), `routes_contenuti.py` (foto, blog, merch), `routes_sito.py` (+`models_sito.py`: home, pagine, menu/contatti/social, testi e quote del tesseramento), `routes_impostazioni.py` (società, utenti, registro, piattaforma), `routes_giornata.py` + `routes_giornata_live.py` (+`giornata_service.py`, `models_giornata.py`: opzioni d'iscrizione, postazioni con scanner QR, cibo/cassa, tempi — vedi docs/GESTIONALE.md), `cli.py`.
- Template `templates/gestionale/` (`_layout.html`, `_macros.html` come `ui`), static `static/gestionale/`.
- Test: `tests/gestionale_helpers.py` (`GestionaleTestCase`: società di prova nuova per classe, cancellata alla fine) + `tests/test_gestionale_*.py`.

## Template e static

- `app/templates/`: sito principale (`base.html`, `home.html`, `membership*.html`, `member_area.html`…) e M4G (`m4g_*.html`, partial `m4g_partials_*.html`, `m4g_macros.html`).
- `app/static/`: `css/`, `js/` (`m4g-*.js`), `m4g/routes/*.gpx`, `lupo/` (**build generata** da `apps/lupo-ammaro`, non editare a mano).

## Test

`tests/test_m4g_pages.py`, `tests/test_wattlab_*.py`, `tests/test_content.py` (foto/blog), `tests/test_gestionale_*.py` — unittest + TestClient. Lanciare sempre con `discover -s tests` (serve `_no_real_email`).
```powershell
python -m unittest discover -s tests -p "test_*.py" -v
```
Pagamenti: `/nexi/success` segna pagato solo con MAC Nexi valido (`_nexi_return_verified`; `NEXI_VERIFY_RETURN=0` lo spegne in emergenza); gli altri casi li chiude `/nexi/notifica`. Password soci: PBKDF2 (`security.verify_member_password` accetta i vecchi SHA-256 e li converte al login). `PRODUCTION=1` (in `render.yaml`): cookie solo HTTPS, HSTS, niente `/docs`.

Env richiesti in CI: `NEXI_ENDPOINT`, `NEXI_SUCCESS_URL`, `NEXI_FAILURE_URL`, `SESSION_SECRET`, `M4G_SITE_PASSWORD`.

## Deploy

Render (`render.yaml` in root): `pip install -r requirements.txt`; `uvicorn app.main:app`. Disco `/data` → `DATABASE_URL=sqlite:////data/amaro.db`, `UPLOAD_PATH=/data/uploads`. Dipendenze: tenere allineati `requirements.txt` (usato da Render/CI) e `pyproject.toml`.
