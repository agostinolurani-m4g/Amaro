---
name: instagram-media
description: Importa nel sito le foto di post Instagram pubblici di @amaro.bici (carosello compreso) e le aggiunge alla galleria/home. Usala quando servono nuove immagini dal profilo Instagram.
---
# Immagini da Instagram

Instagram non permette di elencare i post di un profilo senza login: servono gli **URL dei singoli post** (dall'app: ⋯ → Copia link).

1. Scarica (dalla root del repo, serve `pip install pillow requests`):
   ```bash
   python scripts/instagram_media.py https://www.instagram.com/p/<code>/ --prefix uscita-gravel
   ```
   Salva JPEG ≤1080×1440 in `apps/web/app/static/img/instagram/<prefix>-<code>-<n>.jpg`.
2. Crea la miniatura WebP 800px in `apps/web/app/static/img/site/` (Pillow `thumbnail((800, 800))`, quality 80).
3. Aggiungi la voce in `apps/web/app/site_media.py` (alt in italiano descrittivo, `source_url` = URL del post, `width`/`height` della miniatura).
4. Controlla home e `/galleria` con screenshot (agente `frontend-site`).

Usa solo contenuti dell'associazione o con il permesso di chi è ritratto/autore.
