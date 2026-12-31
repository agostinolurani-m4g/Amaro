"""Contenuti del sito pubblico modificabili dal gestionale (*Sito → Pagine e testi*).

- `DEFAULTS`: tutte le chiavi con il valore predefinito. In tabella `site_settings` finisce
  solo ciò che lo staff ha cambiato.
- `site` (globale Jinja, vedi `install()`): `site.name`, `site.hero_quote`, `site.nav`…
  risolto sulla società della richiesta (dominio) con una piccola cache.
- pagine libere su `/pagine/<slug>`; "associazione" è una pagina di sistema su `/associazione`.
- `robots.txt` e `sitemap.xml`.
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from .config import settings
from .database import DEFAULT_ORG_ID, get_session
from .gestionale.models import Organization
from .gestionale.models_sito import SitePage, SiteSetting
from .gestionale.tenancy import current_org_id, scoped_session

router = APIRouter()

# Discipline del tesseramento: l'elenco è fisso (legato a moduli ed ente), le quote no.
SPORT_TYPE_FEES_DEFAULT: dict[str, int] = {
    "Solo ciclismo": 50,
    "Ciclismo + Atletica": 60,
    "Solo atletica": 15,
}
MAX_FEE_EUR = 2000

# Voci fisse del menu: chiave, etichetta, indirizzo.
NAV_BUILTIN: list[tuple[str, str, str]] = [
    ("associazione", "Associazione", "/associazione"),
    ("calendario", "Calendario", "/calendario"),
    ("blog", "Blog", "/blog"),
    ("foto", "Foto", "/foto"),
    ("merch", "Merch", "/merch"),
    ("tesseramento", "Tesseramento", "/tesseramento"),
]

SOCIALS: list[tuple[str, str]] = [
    ("social_instagram", "Instagram"),
    ("social_facebook", "Facebook"),
    ("social_strava", "Strava"),
    ("social_youtube", "YouTube"),
    ("social_whatsapp", "WhatsApp"),
]

# Pagine di sistema: hanno un indirizzo fisso e non si possono eliminare.
SYSTEM_PAGES: dict[str, dict[str, str]] = {
    "associazione": {"title": "Associazione", "path": "/associazione"},
    "privacy": {"title": "Informativa privacy", "path": "/privacy"},
}
RESERVED_SLUGS = set(SYSTEM_PAGES)

FLAG_KEYS = {
    "notice_active",
    "home_show_calendar",
    "home_show_blog",
    "home_show_photos",
    "home_show_merch",
    "membership_open",
    "nav_show_associazione",
    "nav_show_calendario",
    "nav_show_blog",
    "nav_show_foto",
    "nav_show_merch",
    "nav_show_tesseramento",
}

DEFAULTS: dict[str, str] = {
    # --- identità / SEO
    "site_name": "",  # vuoto = nome della società
    "seo_description": "",
    # --- home: apertura
    "hero_quote": "",
    "hero_image_url": "",
    "hero_image_alt": "",
    "hero_cta1_label": "Tesserati",
    "hero_cta1_url": "/tesseramento",
    "hero_cta2_label": "Calendario eventi",
    "hero_cta2_url": "/calendario",
    # --- avviso in cima a tutte le pagine
    "notice_active": "",
    "notice_text": "",
    "notice_url": "",
    # --- home: sezioni
    "home_show_calendar": "1",
    "home_calendar_title": "Calendario",
    "home_calendar_text": "Eventi in evidenza e calendario del mese corrente.",
    "home_show_blog": "1",
    "home_blog_title": "Dal blog",
    "home_blog_text": "Racconti e notizie dell'associazione.",
    "home_show_photos": "1",
    "home_photos_title": "Foto",
    "home_show_merch": "",
    "home_merch_title": "Merch & Supporto",
    "home_merch_text": "Sostieni l'associazione con l'acquisto dei nostri articoli.",
    # --- tesseramento
    "membership_open": "1",
    "membership_intro": (
        "Scegli la disciplina e completa il pagamento. Dopo il pagamento ti chiederemo i dati "
        "anagrafici e i documenti necessari per finalizzare il tesseramento."
    ),
    "membership_closed_text": (
        "Il tesseramento online al momento è chiuso. Scrivici per informazioni."
    ),
    "membership_fees": "",  # JSON {"Solo ciclismo": 50, ...}; vuoto = quote predefinite
    # --- menu
    "nav_show_associazione": "1",
    "nav_show_calendario": "1",
    "nav_show_blog": "1",
    "nav_show_foto": "1",
    "nav_show_merch": "",
    "nav_show_tesseramento": "1",
    # --- contatti e piè di pagina
    "contact_email": "",
    "contact_phone": "",
    "contact_address": "",
    "social_instagram": "",
    "social_facebook": "",
    "social_strava": "",
    "social_youtube": "",
    "social_whatsapp": "",
    "footer_note": "",
}

# Quello che il sito di Amaro mostrava prima dell'editor: resta il suo punto di partenza.
_AMARO_DEFAULTS: dict[str, str] = {
    "hero_quote": (
        "Questo nostro tempo è un tempo balordo, ma ci sono pur sempre le stelle in cielo "
        "e le biciclette sulle montagne"
    ),
    "hero_image_url": "/static/img/hero.png",
    "hero_image_alt": "Volontari Amaro in bici",
}

_AMARO_ASSOCIAZIONE_HTML = """\
<p>Amaro nasce da un gruppo di amici con la passione per la bici e per la montagna. Il nostro statuto ha al centro le persone e la collettività.</p>
<h2>Statuto</h2>
<p>L'Associazione è costituita per il perseguimento, senza scopo di lucro, di finalità civiche, solidaristiche e di utilità sociale.</p>
<p>In particolare, nel perseguimento delle proprie finalità istituzionali, l'Associazione si propone di:</p>
<ul>
<li>promuovere l'esercizio di attività sportive dilettantistiche, mediante iniziative finalizzate al miglioramento fisico e psichico della persona;</li>
<li>operare per la realizzazione di iniziative in ambito sportivo dilettantistico, anche in collaborazione con altre organizzazioni;</li>
<li>informare e stimolare l'opinione pubblica alla cultura e allo sport quale diritto di tutti, nonché strumento di benessere fisico e mentale, di educazione e di crescita personale, di integrazione e di inclusione sociale, di valorizzazione delle diversità e delle potenzialità di ciascuno, operando affinché vengano garantite le condizioni che permettano a tutti di accedere alle attività ricreative e culturali, nonché all'attività sportiva;</li>
<li>organizzare, gestire e partecipare a manifestazioni sportive e ricreative, gare, raduni, escursioni, viaggi e altre iniziative che consentano di scoprire nuove destinazioni e di confrontarsi con altri appassionati di bicicletta, alla ricerca di nuovi percorsi e di nuove sfide;</li>
<li>favorire il divertimento in bici e dopo la bici, attraverso la creazione di un clima di amicizia e di solidarietà tra i soci e con le altre realtà associative e sociali, favorendo momenti di aggregazione e di convivialità;</li>
<li>promuovere il rispetto e il mantenimento della natura, attraverso la sensibilizzazione dei soci e dei partecipanti alle attività dell'Associazione al valore ambientale e paesaggistico dei luoghi in cui si svolge la pratica ciclistica;</li>
<li>incentivare il miglioramento delle condizioni delle strade e dei sentieri, attraverso la segnalazione e la collaborazione con le autorità competenti per la risoluzione dei problemi di sicurezza e di manutenzione delle infrastrutture;</li>
<li>promuovere l'utilizzo della bicicletta quale mezzo di trasporto, in contesti urbani ed extraurbani, al fine di aumentarne la sicurezza e favorire la diffusione di buone pratiche basate sul rispetto e l'educazione alla condivisione degli spazi della viabilità, realizzando progetti e campagne, anche in collaborazione con altre realtà associative e istituzionali;</li>
<li>incentivare e sviluppare l'associazionismo, in tutte le sue forme, attraverso progetti solidaristici e di volontariato.</li>
</ul>
"""


def defaults_for(org_id: int) -> dict[str, str]:
    values = dict(DEFAULTS)
    if org_id == DEFAULT_ORG_ID:
        values.update(_AMARO_DEFAULTS)
    return values


def _privacy_default_html(org: dict[str, Any]) -> str:
    """Bozza di informativa (artt. 13-14 GDPR) con i dati della società: va riletta e
    completata da chi risponde del trattamento prima di considerarla definitiva."""
    name = xml_escape(org.get("legal_name") or org.get("name") or "L'associazione")
    details = [name]
    if org.get("address_line"):
        details.append("con sede in " + xml_escape(org["address_line"]))
    if org.get("tax_code"):
        details.append("C.F. " + xml_escape(org["tax_code"]))
    contact = xml_escape(org.get("email") or "")
    contact_html = (
        f' scrivendo a <a href="mailto:{contact}">{contact}</a>' if contact else " ai recapiti dell'associazione"
    )
    return f"""\
<h2>Chi tratta i dati</h2>
<p>Il titolare del trattamento è {", ".join(details)}.</p>
<h2>Quali dati e perché</h2>
<ul>
<li><strong>Tesseramento</strong>: dati anagrafici, codice fiscale, contatti, documento d'identità, tessera sanitaria e certificato medico, per iscriverti all'associazione, tesserarti presso l'ente di affiliazione, attivare l'assicurazione e rispettare gli obblighi di legge sulla tutela sanitaria (esecuzione del rapporto associativo e obblighi di legge; per i dati sulla salute, il tuo consenso).</li>
<li><strong>Iscrizione agli eventi</strong>: dati anagrafici, contatti ed eventuali certificati richiesti, per organizzare l'evento.</li>
<li><strong>Pagamenti</strong>: avvengono sulla pagina sicura del gestore (Nexi); l'associazione non vede né conserva i dati della carta.</li>
<li><strong>Comunicazioni</strong>: email di servizio su tesseramento, eventi e vita associativa.</li>
<li><strong>Foto e video</strong> degli eventi: pubblicati solo con il consenso chiesto al momento dell'iscrizione.</li>
</ul>
<h2>Chi li riceve</h2>
<p>L'ente di affiliazione e la relativa compagnia assicurativa, i fornitori tecnici del sito (hosting, posta elettronica, pagamenti) e le autorità quando la legge lo richiede. I dati non vengono venduti né usati per pubblicità di terzi.</p>
<h2>Per quanto tempo</h2>
<p>Per la durata del rapporto associativo e, dopo, per il tempo richiesto dalle norme civili, fiscali e sportive (di regola dieci anni per i documenti contabili). I certificati medici sono conservati fino alla scadenza e per il periodo previsto dalla normativa.</p>
<h2>Cookie</h2>
<p>Il sito usa solo cookie tecnici necessari al funzionamento (sessione di accesso e pagamento). Non usa cookie di profilazione.</p>
<h2>I tuoi diritti</h2>
<p>Puoi chiedere accesso, rettifica, cancellazione, limitazione, portabilità dei dati, opporti al trattamento e revocare il consenso{contact_html}. Puoi inoltre presentare reclamo al Garante per la protezione dei dati personali (garanteprivacy.it).</p>
"""


def default_page_html(slug: str, org_id: int, org_name: str = "", org: dict[str, Any] | None = None) -> str:
    if slug == "privacy":
        return _privacy_default_html(org or {"name": org_name})
    if slug == "associazione":
        if org_id == DEFAULT_ORG_ID:
            return _AMARO_ASSOCIAZIONE_HTML
        return (
            f"<p>{xml_escape(org_name or 'La nostra associazione')}: racconta qui chi siete, "
            "cosa fate e come partecipare.</p>"
        )
    return ""


def parse_fees(raw: str | None) -> dict[str, int]:
    """Quote per disciplina: quelle salvate, altrimenti le predefinite."""
    fees = dict(SPORT_TYPE_FEES_DEFAULT)
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    if isinstance(data, dict):
        for sport in fees:
            value = data.get(sport)
            if isinstance(value, int) and not isinstance(value, bool) and 0 < value <= MAX_FEE_EUR:
                fees[sport] = value
    return fees


class SiteView:
    """Fotografia dei contenuti del sito di una società (solo dati semplici: va in cache)."""

    def __init__(self, org: dict[str, Any], values: dict[str, str], pages: list[dict[str, Any]]):
        self.org = org
        self.values = values
        self.pages = pages

    def __getattr__(self, key: str) -> str:
        try:
            return self.__dict__["values"][key]
        except KeyError as exc:
            raise AttributeError(key) from exc

    def flag(self, key: str) -> bool:
        return bool(self.values.get(key))

    @property
    def name(self) -> str:
        return self.values.get("site_name") or self.org.get("name") or settings.app_name

    @property
    def legal_name(self) -> str:
        return self.org.get("legal_name") or self.name

    @property
    def logo_url(self) -> str | None:
        if self.org.get("logo_url"):
            return self.org["logo_url"]
        return "/static/img/logo.png" if self.org.get("id") == DEFAULT_ORG_ID else None

    @property
    def description(self) -> str:
        return self.values.get("seo_description") or ""

    @property
    def email(self) -> str:
        return self.values.get("contact_email") or self.org.get("email") or ""

    @property
    def phone(self) -> str:
        return self.values.get("contact_phone") or self.org.get("phone") or ""

    @property
    def address(self) -> str:
        return self.values.get("contact_address") or self.org.get("address_line") or ""

    @property
    def nav(self) -> list[dict[str, str]]:
        items = [
            {"label": label, "href": href, "key": key}
            for key, label, href in NAV_BUILTIN
            if self.flag(f"nav_show_{key}")
        ]
        extra = [
            {"label": p["title"], "href": p["href"], "key": f"pagina-{p['slug']}"}
            for p in self.pages
            if p["show_in_nav"]
        ]
        # le pagine libere stanno prima di Tesseramento, che chiude il menu
        if items and items[-1]["key"] == "tesseramento":
            return items[:-1] + extra + items[-1:]
        return items + extra

    @property
    def footer_links(self) -> list[dict[str, str]]:
        links = [{"label": i["label"], "href": i["href"]} for i in self.nav]
        seen = {link["href"] for link in links}
        for page in self.pages:
            if page["show_in_footer"] and page["href"] not in seen:
                links.append({"label": page["title"], "href": page["href"]})
        links.append({"label": "Area tesserati", "href": "/area-tesserati"})
        links.append({"label": "Privacy", "href": "/privacy"})
        return links

    @property
    def socials(self) -> list[dict[str, str]]:
        return [
            {"label": label, "href": self.values[key]}
            for key, label in SOCIALS
            if self.values.get(key)
        ]

    @property
    def fees(self) -> dict[str, int]:
        return parse_fees(self.values.get("membership_fees"))


_CACHE: dict[int, tuple[float, SiteView]] = {}
_CACHE_TTL = 30.0


def invalidate(org_id: int | None = None) -> None:
    if org_id is None:
        _CACHE.clear()
    else:
        _CACHE.pop(org_id, None)


def load_values(session: Session, org_id: int) -> dict[str, str]:
    values = defaults_for(org_id)
    for row in session.query(SiteSetting).all():
        if row.key in values and row.value is not None:
            values[row.key] = row.value
    return values


def _build(org_id: int) -> SiteView:
    with scoped_session(org_id) as session:
        org = session.get(Organization, org_id)
        org_data: dict[str, Any] = {"id": org_id}
        if org is not None:
            place = " ".join(p for p in (org.postal_code, org.city) if p)
            if org.province:
                place = f"{place} ({org.province})".strip()
            org_data.update(
                name=org.name,
                legal_name=org.display_name,
                logo_url=org.logo_url,
                email=org.email,
                phone=org.phone,
                tax_code=org.tax_code,
                vat_number=org.vat_number,
                address_line=", ".join(p for p in (org.address, place) if p),
                accent=org.accent,
            )
        try:
            values = load_values(session, org_id)
            pages = [
                {
                    "slug": p.slug,
                    "title": p.title,
                    "href": f"/pagine/{p.slug}",
                    "show_in_nav": bool(p.show_in_nav),
                    "show_in_footer": bool(p.show_in_footer),
                }
                for p in session.query(SitePage)
                .filter(SitePage.is_published.is_(True), SitePage.slug.notin_(RESERVED_SLUGS))
                .order_by(SitePage.position, SitePage.title)
            ]
        except Exception:  # tabelle non ancora create (primissimo avvio)
            session.rollback()
            values, pages = defaults_for(org_id), []
    return SiteView(org_data, values, pages)


def get_site(org_id: int | None = None) -> SiteView:
    if org_id is None:
        org_id = current_org_id() or DEFAULT_ORG_ID
    now = time.monotonic()
    cached = _CACHE.get(org_id)
    if cached and now - cached[0] < _CACHE_TTL:
        return cached[1]
    view = _build(org_id)
    _CACHE[org_id] = (now, view)
    return view


class _SiteProxy:
    """Nei template `site.<cosa>` legge i contenuti della società della richiesta."""

    def __getattr__(self, key: str) -> Any:
        return getattr(get_site(), key)


def membership_fees() -> dict[str, int]:
    return get_site().fees


def membership_open() -> bool:
    return get_site().flag("membership_open")


_templates: Jinja2Templates | None = None


def install(templates: Jinja2Templates) -> None:
    global _templates
    _templates = templates
    templates.env.globals["site"] = _SiteProxy()


# ---------------------------------------------------------------------------
# Pagine pubbliche
# ---------------------------------------------------------------------------


def render_page(
    request: Request,
    *,
    title: str,
    body_html: str,
    description: str = "",
    preview: bool = False,
) -> HTMLResponse:
    assert _templates is not None, "site_content.install() non chiamato"
    return _templates.TemplateResponse(
        "page.html",
        {
            "request": request,
            "settings": settings,
            "page_title": title,
            "page_body": body_html,
            "page_description": description,
            "preview": preview,
        },
        headers={"X-Robots-Tag": "noindex"} if preview else None,
    )


def render_system_page(request: Request, session: Session, slug: str) -> HTMLResponse:
    page = session.query(SitePage).filter(SitePage.slug == slug).first()
    site = get_site()
    if page is not None and page.is_published:
        return render_page(
            request,
            title=page.title,
            body_html=page.body_html or "",
            description=page.meta_description or "",
        )
    if page is not None:  # la pagina di sistema è stata nascosta
        raise HTTPException(status_code=404, detail="Pagina non trovata")
    return render_page(
        request,
        title=SYSTEM_PAGES[slug]["title"],
        body_html=default_page_html(
            slug, site.org.get("id") or DEFAULT_ORG_ID, site.name, site.org
        ),
    )


@router.get("/privacy", response_class=HTMLResponse)
def privacy_page(request: Request, session: Session = Depends(get_session)) -> HTMLResponse:
    return render_system_page(request, session, "privacy")


@router.get("/pagine/{slug}", response_class=HTMLResponse)
def custom_page(slug: str, request: Request, session: Session = Depends(get_session)) -> HTMLResponse:
    page = (
        session.query(SitePage)
        .filter(SitePage.slug == slug, SitePage.is_published.is_(True))
        .first()
    )
    if page is None or slug in RESERVED_SLUGS:
        raise HTTPException(status_code=404, detail="Pagina non trovata")
    return render_page(
        request,
        title=page.title,
        body_html=page.body_html or "",
        description=page.meta_description or "",
    )


def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


@router.get("/robots.txt", include_in_schema=False)
def robots_txt(request: Request) -> PlainTextResponse:
    lines = [
        "User-agent: *",
        "Disallow: /gestionale",
        "Disallow: /admin",
        "Disallow: /area-tesserati",
        "Disallow: /api/",
        "Disallow: /dl/",
        f"Sitemap: {_base_url(request)}/sitemap.xml",
    ]
    return PlainTextResponse("\n".join(lines) + "\n")


@router.get("/sitemap.xml", include_in_schema=False)
def sitemap_xml(request: Request, session: Session = Depends(get_session)) -> Response:
    from .models import BlogPost, Event, PhotoAlbum

    base = _base_url(request)
    site = get_site()
    urls: list[tuple[str, datetime | None]] = [("/", None)]
    urls += [(item["href"], None) for item in site.nav if item["href"].startswith("/")]
    for page in site.pages:
        urls.append((page["href"], None))
    for event in session.query(Event).filter(Event.slug.isnot(None), Event.is_draft.isnot(True)).order_by(Event.id.desc()).limit(500):
        urls.append((f"/eventi/{event.slug}", None))
    for post in (
        session.query(BlogPost)
        .filter(BlogPost.is_published.is_(True))
        .order_by(BlogPost.id.desc())
        .limit(1000)
    ):
        urls.append((f"/blog/{post.slug}", post.published_at))
    for album in session.query(PhotoAlbum).filter(PhotoAlbum.is_published.is_(True)).limit(1000):
        urls.append((f"/foto/{album.slug}", None))
    seen: set[str] = set()
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for path, modified in urls:
        if path in seen:
            continue
        seen.add(path)
        lastmod = f"<lastmod>{modified.date().isoformat()}</lastmod>" if modified else ""
        parts.append(f"<url><loc>{xml_escape(base + path)}</loc>{lastmod}</url>")
    parts.append("</urlset>")
    return Response("\n".join(parts), media_type="application/xml")
