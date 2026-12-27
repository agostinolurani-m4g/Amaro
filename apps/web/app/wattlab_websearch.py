"""Ricerca web leggera per il coach (pagina HTML di DuckDuckGo, senza chiave).

Come `apps/lupo-ammaro/server/webSearch.mjs` del server di sviluppo.
"""

from __future__ import annotations

import html
import re

import requests

SEARCH_URL = "https://html.duckduckgo.com/html/"
_LINK = re.compile(r'<a\b([^>]*\bresult__a\b[^>]*)>(.*?)</a>', re.S | re.I)
_SNIPPET = re.compile(r'\bresult__snippet\b[^>]*>(.*?)</(?:a|td)>', re.S | re.I)
_HREF = re.compile(r'href="([^"]+)"', re.I)


def _text(raw: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", raw)).split())


def parse_results(page: str, limit: int = 5) -> list[dict]:
    results: list[dict] = []
    links = list(_LINK.finditer(page))
    for index, link in enumerate(links):
        href = _HREF.search(link.group(1))
        url = html.unescape(href.group(1)) if href else ""
        if url.startswith("//"):
            url = f"https:{url}"
        title = _text(link.group(2))
        # solo indirizzi web veri, niente annunci
        if not title or not url.startswith(("https://", "http://")) or "duckduckgo.com/y.js" in url:
            continue
        end = links[index + 1].start() if index + 1 < len(links) else len(page)
        snippet = _SNIPPET.search(page, link.end(), end)
        results.append({"title": title, "url": url, "snippet": _text(snippet.group(1)) if snippet else ""})
        if len(results) >= limit:
            break
    return results


def search_web(query: str) -> tuple[list[dict], str | None]:
    try:
        response = requests.post(
            SEARCH_URL,
            params={"q": query},
            data={"q": query},
            headers={"User-Agent": "WattLabCoach/1.0 (training app)"},
            timeout=8,
        )
    except requests.RequestException:
        return [], "Ricerca web non disponibile."
    if response.status_code != 200:
        return [], f"Ricerca non disponibile ({response.status_code})."
    results = parse_results(response.text)
    return results, None if results else "Nessun risultato trovato."
