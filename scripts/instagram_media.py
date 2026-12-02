"""Scarica le immagini di post Instagram PUBBLICI nel sito (static/img/instagram/).

Uso (dalla root del repo):
    python scripts/instagram_media.py https://www.instagram.com/p/<shortcode>/ [altri URL...] --prefix uscita-gravel

Come funziona: legge la pagina embed pubblica del post (/p/<code>/embed/captioned/),
estrae gli URL `display_url` (anche dei caroselli) e salva JPEG max 1080x1440.
Instagram non permette di elencare i post di un profilo senza login: gli URL dei
post vanno copiati a mano dall'app ("Copia link").

Requisiti: requests, pillow (pip install pillow). Usare solo per contenuti
dell'associazione (@amaro.bici) o con permesso dell'autore.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "apps" / "web" / "app" / "static" / "img" / "instagram"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}


def shortcode(url: str) -> str:
    m = re.search(r"instagram\.com/(?:p|reel)/([A-Za-z0-9_-]+)", url)
    if not m:
        raise ValueError(f"URL post non valido: {url}")
    return m.group(1)


def image_urls(code: str) -> list[str]:
    html = requests.get(f"https://www.instagram.com/p/{code}/embed/captioned/", headers=UA, timeout=20).text
    urls: list[str] = []
    for m in re.finditer(r'display_url\\":\\"(.*?)\\"', html):
        u = json.loads('"' + m.group(1) + '"')
        if "\\" in u:
            u = json.loads('"' + u + '"')
        if u not in urls:
            urls.append(u)
    if not urls:  # post singolo: ripiega su og:image della pagina
        page = requests.get(f"https://www.instagram.com/p/{code}/", headers=UA, timeout=20).text
        m = re.search(r'og:image" content="([^"]+)"', page)
        if m:
            urls.append(m.group(1).replace("&amp;", "&"))
    return urls


def main() -> int:
    from PIL import Image

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("urls", nargs="+")
    parser.add_argument("--prefix", default="ig", help="prefisso nome file (es. uscita-gravel)")
    args = parser.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    saved = 0
    for url in args.urls:
        code = shortcode(url)
        for i, img_url in enumerate(image_urls(code), 1):
            resp = requests.get(img_url, headers=UA, timeout=30)
            if resp.status_code != 200 or not resp.headers.get("content-type", "").startswith("image"):
                print(f"  ! {code} #{i}: download fallito ({resp.status_code})", file=sys.stderr)
                continue
            im = Image.open(io.BytesIO(resp.content)).convert("RGB")
            im.thumbnail((1080, 1440))
            dest = OUT_DIR / f"{args.prefix}-{code}-{i}.jpg"
            im.save(dest, quality=82, optimize=True, progressive=True)
            saved += 1
            print(f"  ✓ {dest.relative_to(ROOT)} ({im.width}x{im.height})")
    print(f"Salvate {saved} immagini. Aggiungile a apps/web/app/site_media.py per usarle nel sito.")
    return 0 if saved else 1


if __name__ == "__main__":
    raise SystemExit(main())
