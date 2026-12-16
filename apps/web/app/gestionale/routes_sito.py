"""Sito pubblico modificabile dal gestionale: home, pagine, menu, contatti, tesseramento.

Tutte le rotte richiedono `contenuti.edit` e la funzione "sito"; le quote del tesseramento
le cambia solo chi ha `impostazioni.edit`. Valori e predefiniti: `app/site_content.py`.
"""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from .. import content, site_content
from ..models import Photo
from . import mailer
from .core import PREFIX, Ctx, form_flag, form_text, get_ctx, not_found, parse_int, slugify
from .models_sito import SitePage, SiteSetting

router = APIRouter(prefix=PREFIX, include_in_schema=False)

_LINK_RE = re.compile(r"^(/(?!/)|https?://|mailto:|tel:)\S*$", re.IGNORECASE)
_WEB_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)
_MEDIA_URL_RE = re.compile(r"^/media/([0-9a-f]{32}\.[a-z]{3,4})$")

# campo -> (etichetta, lunghezza massima)
HOME_TEXT: dict[str, tuple[str, int]] = {
    "hero_quote": ("Frase di apertura", 400),
    "hero_image_alt": ("Descrizione della foto", 200),
    "hero_cta1_label": ("Primo pulsante: testo", 40),
    "hero_cta2_label": ("Secondo pulsante: testo", 40),
    "notice_text": ("Testo dell'avviso", 240),
    "home_calendar_title": ("Titolo sezione calendario", 80),
    "home_calendar_text": ("Sottotitolo calendario", 240),
    "home_blog_title": ("Titolo sezione blog", 80),
    "home_blog_text": ("Sottotitolo blog", 240),
    "home_photos_title": ("Titolo sezione foto", 80),
    "home_merch_title": ("Titolo sezione merch", 80),
    "home_merch_text": ("Sottotitolo merch", 240),
}
HOME_LINKS = {
    "hero_cta1_url": "Primo pulsante: indirizzo",
    "hero_cta2_url": "Secondo pulsante: indirizzo",
    "notice_url": "Link dell'avviso",
}
HOME_FLAGS = ["notice_active", "home_show_calendar", "home_show_blog", "home_show_photos", "home_show_merch"]

CONTACT_TEXT: dict[str, tuple[str, int]] = {
    "site_name": ("Nome del sito", 80),
    "seo_description": ("Descrizione per i motori di ricerca", 300),
    "contact_phone": ("Telefono", 40),
    "contact_address": ("Indirizzo", 240),
    "footer_note": ("Nota a piè di pagina", 300),
}
NAV_FLAGS = [f"nav_show_{key}" for key, _label, _href in site_content.NAV_BUILTIN]


def _guard(ctx: Ctx) -> None:
    ctx.require("contenuti.edit")
    ctx.require_feature("sito")


def _values(ctx: Ctx) -> dict[str, str]:
    return site_content.load_values(ctx.db, ctx.org.id)


def _store(ctx: Ctx, changes: dict[str, str], summary: str) -> None:
    """Salva solo ciò che differisce dal predefinito (così i predefiniti restano vivi)."""
    defaults = site_content.defaults_for(ctx.org.id)
    rows = {row.key: row for row in ctx.db.query(SiteSetting).all()}
    for key, value in changes.items():
        row = rows.get(key)
        if value == defaults.get(key):
            if row is not None:
                ctx.db.delete(row)
        elif row is None:
            ctx.db.add(SiteSetting(key=key, value=value))
        else:
            row.value = value
    ctx.audit("modifica", "sito", None, summary)
    site_content.invalidate(ctx.org.id)


def _public_url(ctx: Ctx, path: str = "/") -> str | None:
    hosts = ctx.org.host_list
    return f"https://{hosts[0]}{path}" if hosts else None


def _render(ctx: Ctx, template: str, sub: str, status_code: int = 200, **context):  # type: ignore[no-untyped-def]
    return ctx.render(
        template,
        status_code=status_code,
        active="sito",
        sub=sub,
        public_url=_public_url(ctx),
        **context,
    )


def _uploaded(form, name: str) -> UploadFile | None:  # type: ignore[no-untyped-def]
    item = form.get(name)
    return item if isinstance(item, UploadFile) and item.filename else None


def _delete_site_media(ctx: Ctx, url: str | None) -> None:
    match = _MEDIA_URL_RE.match(url or "")
    if not match:
        return
    photo = (
        ctx.db.query(Photo)
        .filter(Photo.stored_filename == match.group(1), Photo.source == "site")
        .first()
    )
    if photo is not None:
        content.delete_photo(ctx.db, photo)


# ===========================================================================
# HOME
# ===========================================================================


@router.get("/sito")
def sito_home(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    return _render(ctx, "sito_home.html", "home", v=_values(ctx), errors=[])


@router.post("/sito")
async def sito_home_save(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    form = await ctx.form(max_files=1)
    old = _values(ctx)
    new: dict[str, str] = {}
    errors: list[str] = []
    for key, (_label, max_len) in HOME_TEXT.items():
        new[key] = form_text(form, key, max_len) or ""
    for key, label in HOME_LINKS.items():
        value = form_text(form, key, 300) or ""
        if value and not _LINK_RE.match(value):
            errors.append(f"{label}: usa un indirizzo che inizia con / oppure https://")
        new[key] = value
    for key in HOME_FLAGS:
        new[key] = "1" if form_flag(form, key) else ""
    if new["notice_active"] and not new["notice_text"]:
        errors.append("Per mostrare l'avviso scrivi il testo.")
    new["hero_image_url"] = old["hero_image_url"]
    if errors:
        return _render(ctx, "sito_home.html", "home", 400, v={**old, **new}, errors=errors)

    upload = _uploaded(form, "hero_image")
    if upload is not None:
        data = await upload.read()
        try:
            photo = await run_in_threadpool(
                content.create_photo, ctx.db, data, upload.filename, None, False, "site"
            )
        except content.PhotoError as exc:
            ctx.db.rollback()
            return _render(ctx, "sito_home.html", "home", 400, v={**old, **new}, errors=[str(exc)])
        _delete_site_media(ctx, old["hero_image_url"])
        new["hero_image_url"] = photo.url
    elif form_flag(form, "hero_image_remove"):
        _delete_site_media(ctx, old["hero_image_url"])
        new["hero_image_url"] = ""
    elif form_flag(form, "hero_image_reset"):
        _delete_site_media(ctx, old["hero_image_url"])
        new["hero_image_url"] = site_content.defaults_for(ctx.org.id)["hero_image_url"]

    _store(ctx, new, "Home del sito")
    ctx.flash("Home aggiornata: le modifiche sono già sul sito.")
    return ctx.redirect(f"{PREFIX}/sito")


# ===========================================================================
# MENU, CONTATTI, SOCIAL
# ===========================================================================


@router.get("/sito/contatti")
def sito_contatti(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    return _render(
        ctx, "sito_contatti.html", "contatti", v=_values(ctx), errors=[],
        nav_builtin=site_content.NAV_BUILTIN, socials=site_content.SOCIALS,
    )


@router.post("/sito/contatti")
async def sito_contatti_save(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    form = await ctx.form()
    new: dict[str, str] = {}
    errors: list[str] = []
    for key, (_label, max_len) in CONTACT_TEXT.items():
        new[key] = form_text(form, key, max_len) or ""
    email = form_text(form, "contact_email", 160) or ""
    if email and not mailer.valid_email(email):
        errors.append("L'email di contatto non è valida.")
    new["contact_email"] = email
    for key, label in site_content.SOCIALS:
        value = form_text(form, key, 300) or ""
        if value and not _WEB_RE.match(value):
            errors.append(f"{label}: incolla l'indirizzo completo (https://…).")
        new[key] = value
    for key in NAV_FLAGS:
        new[key] = "1" if form_flag(form, key) else ""
    if errors:
        return _render(
            ctx, "sito_contatti.html", "contatti", 400, v={**_values(ctx), **new}, errors=errors,
            nav_builtin=site_content.NAV_BUILTIN, socials=site_content.SOCIALS,
        )
    _store(ctx, new, "Menu, contatti e social del sito")
    ctx.flash("Menu e contatti aggiornati.")
    return ctx.redirect(f"{PREFIX}/sito/contatti")


# ===========================================================================
# TESSERAMENTO
# ===========================================================================


def _render_tesseramento(ctx: Ctx, values: dict[str, str], fees: dict[str, object], errors: list[str], status_code: int = 200):  # type: ignore[no-untyped-def]
    return _render(
        ctx, "sito_tesseramento.html", "tesseramento", status_code,
        v=values, fees=fees, errors=errors, can_fees=ctx.can("impostazioni.edit"),
    )


@router.get("/sito/tesseramento")
def sito_tesseramento(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    values = _values(ctx)
    return _render_tesseramento(ctx, values, site_content.parse_fees(values["membership_fees"]), [])


@router.post("/sito/tesseramento")
async def sito_tesseramento_save(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    form = await ctx.form()
    old = _values(ctx)
    errors: list[str] = []
    new = {
        "membership_open": "1" if form_flag(form, "membership_open") else "",
        "membership_intro": form_text(form, "membership_intro", 600) or "",
        "membership_closed_text": form_text(form, "membership_closed_text", 400) or "",
    }
    fees: dict[str, object] = dict(site_content.parse_fees(old["membership_fees"]))
    summary = "Testi del tesseramento"
    if ctx.can("impostazioni.edit"):
        parsed: dict[str, int] = {}
        for index, sport in enumerate(site_content.SPORT_TYPE_FEES_DEFAULT):
            raw = str(form.get(f"fee_{index}") or "").strip()
            fees[sport] = raw
            try:
                value = parse_int(raw, minimum=1, maximum=site_content.MAX_FEE_EUR)
            except ValueError:
                value = None
            if value is None:
                errors.append(f"Quota «{sport}»: scrivi un importo intero in euro (da 1 a {site_content.MAX_FEE_EUR}).")
            else:
                parsed[sport] = value
        if not errors:
            before = site_content.parse_fees(old["membership_fees"])
            if parsed != before:
                summary = "Quote tesseramento: " + ", ".join(
                    f"{s} {before[s]}→{parsed[s]} €" for s in parsed if parsed[s] != before[s]
                )
            new["membership_fees"] = (
                "" if parsed == site_content.SPORT_TYPE_FEES_DEFAULT else json.dumps(parsed)
            )
    if errors:
        return _render_tesseramento(ctx, {**old, **new}, fees, errors, 400)
    _store(ctx, new, summary)
    ctx.flash("Tesseramento aggiornato.")
    return ctx.redirect(f"{PREFIX}/sito/tesseramento")


# ===========================================================================
# PAGINE
# ===========================================================================


def _page_or_404(ctx: Ctx, page_id: int) -> SitePage:
    page = ctx.db.get(SitePage, page_id)
    if page is None or page.organization_id != ctx.org.id:
        raise not_found("Pagina")
    return page


def _system_page(ctx: Ctx, slug: str) -> SitePage | None:
    return ctx.db.query(SitePage).filter(SitePage.slug == slug).first()


def _page_values(ctx: Ctx, page: SitePage | None, system_slug: str | None) -> dict[str, object]:
    if page is not None:
        return {
            "title": page.title,
            "slug": page.slug,
            "body_html": page.body_html or "",
            "meta_description": page.meta_description or "",
            "is_published": page.is_published,
            "show_in_nav": page.show_in_nav,
            "show_in_footer": page.show_in_footer,
            "position": page.position,
        }
    if system_slug:
        return {
            "title": site_content.SYSTEM_PAGES[system_slug]["title"],
            "slug": system_slug,
            "body_html": site_content.default_page_html(
                system_slug, ctx.org.id, ctx.org.name, site_content.get_site(ctx.org.id).org
            ),
            "meta_description": "",
            "is_published": True,
            "show_in_nav": False,
            "show_in_footer": False,
            "position": 0,
        }
    return {
        "title": "", "slug": "", "body_html": "", "meta_description": "",
        "is_published": True, "show_in_nav": False, "show_in_footer": True, "position": 0,
    }


def _render_page_form(ctx: Ctx, page: SitePage | None, system_slug: str | None, values: dict, error: str | None = None):  # type: ignore[no-untyped-def]
    if system_slug:
        action = f"{PREFIX}/sito/pagine/sistema/{system_slug}"
        public_path = site_content.SYSTEM_PAGES[system_slug]["path"]
    else:
        action = f"{PREFIX}/sito/pagine/{page.id if page else 'nuova'}"
        public_path = f"/pagine/{page.slug}" if page else None
    return _render(
        ctx, "sito_pagina.html", "pagine", 400 if error else 200,
        page=page, system_slug=system_slug, form=values, error=error, action=action,
        public_path=public_path,
        page_public_url=_public_url(ctx, public_path) if public_path else None,
    )


@router.get("/sito/pagine")
def sito_pagine(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    pages = ctx.db.query(SitePage).order_by(SitePage.position, SitePage.title).all()
    by_slug = {p.slug: p for p in pages}
    system = [
        {"slug": slug, "title": (by_slug[slug].title if slug in by_slug else info["title"]),
         "path": info["path"], "page": by_slug.get(slug)}
        for slug, info in site_content.SYSTEM_PAGES.items()
    ]
    custom = [p for p in pages if p.slug not in site_content.RESERVED_SLUGS]
    return _render(ctx, "sito_pagine.html", "pagine", system=system, pages=custom)


@router.get("/sito/pagine/nuova")
def sito_pagina_new(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    return _render_page_form(ctx, None, None, _page_values(ctx, None, None))


@router.post("/sito/pagine/nuova")
async def sito_pagina_create(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    return await _page_save(ctx, await ctx.form(), None, None)


@router.get("/sito/pagine/sistema/{slug}")
def sito_pagina_system(slug: str, ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    if slug not in site_content.SYSTEM_PAGES:
        raise not_found("Pagina")
    page = _system_page(ctx, slug)
    return _render_page_form(ctx, page, slug, _page_values(ctx, page, slug))


@router.post("/sito/pagine/sistema/{slug}")
async def sito_pagina_system_save(slug: str, ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    if slug not in site_content.SYSTEM_PAGES:
        raise not_found("Pagina")
    return await _page_save(ctx, await ctx.form(), _system_page(ctx, slug), slug)


@router.post("/sito/immagine")
async def sito_image(ctx: Ctx = Depends(get_ctx)):
    """Upload dal pulsante immagine dell'editor delle pagine."""
    _guard(ctx)
    form = await ctx.form(max_files=1)
    upload = _uploaded(form, "file")
    if upload is None:
        return JSONResponse({"error": "Nessuna foto ricevuta."}, status_code=400)
    data = await upload.read()
    try:
        photo = await run_in_threadpool(
            content.create_photo, ctx.db, data, upload.filename, None, False, "site"
        )
    except content.PhotoError as exc:
        ctx.db.rollback()
        return JSONResponse({"error": str(exc)}, status_code=400)
    ctx.db.commit()
    return JSONResponse({"url": photo.url})


@router.get("/sito/pagine/{page_id:int}")
def sito_pagina_edit(page_id: int, ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    page = _page_or_404(ctx, page_id)
    if page.slug in site_content.RESERVED_SLUGS:
        return ctx.redirect(f"{PREFIX}/sito/pagine/sistema/{page.slug}")
    return _render_page_form(ctx, page, None, _page_values(ctx, page, None))


@router.post("/sito/pagine/{page_id:int}")
async def sito_pagina_update(page_id: int, ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    page = _page_or_404(ctx, page_id)
    system_slug = page.slug if page.slug in site_content.RESERVED_SLUGS else None
    return await _page_save(ctx, await ctx.form(), page, system_slug)


@router.get("/sito/pagine/{page_id:int}/anteprima")
def sito_pagina_preview(page_id: int, ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    page = _page_or_404(ctx, page_id)
    return site_content.render_page(
        ctx.request, title=page.title, body_html=page.body_html or "", preview=True
    )


@router.post("/sito/pagine/{page_id:int}/elimina")
async def sito_pagina_delete(page_id: int, ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    await ctx.form()
    page = _page_or_404(ctx, page_id)
    title, was_system = page.title, page.slug in site_content.RESERVED_SLUGS
    for name in content.media_names_in_html(page.body_html):
        photo = ctx.db.query(Photo).filter(Photo.stored_filename == name, Photo.source == "site").first()
        if photo is not None:
            content.delete_photo(ctx.db, photo)
    ctx.db.delete(page)
    ctx.audit("elimina", "pagina sito", page_id, title)
    site_content.invalidate(ctx.org.id)
    ctx.flash(
        f"«{title}» riportata al testo predefinito." if was_system else f"Pagina «{title}» eliminata."
    )
    return ctx.redirect(f"{PREFIX}/sito/pagine")


async def _page_save(ctx: Ctx, form, page: SitePage | None, system_slug: str | None):  # type: ignore[no-untyped-def]
    title = form_text(form, "title", 200) or ""
    slug_input = str(form.get("slug") or "").strip()
    body_html = content.sanitize_blog_html(str(form.get("body_html") or ""))
    try:
        position = parse_int(form.get("position"), minimum=0, maximum=9999) or 0
    except ValueError:
        position = 0
    values = {
        "title": title,
        "slug": system_slug or slug_input,
        "body_html": body_html,
        "meta_description": form_text(form, "meta_description", 300) or "",
        "is_published": form_flag(form, "is_published"),
        "show_in_nav": form_flag(form, "show_in_nav") and not system_slug,
        "show_in_footer": form_flag(form, "show_in_footer") and not system_slug,
        "position": position,
    }
    if not title:
        return _render_page_form(ctx, page, system_slug, values, "Il titolo è obbligatorio.")
    if values["is_published"] and not content.html_to_text(body_html) and "<img" not in body_html:
        return _render_page_form(ctx, page, system_slug, values, "Non puoi pubblicare una pagina vuota.")

    if system_slug:
        slug = system_slug
    else:
        slug = slugify(slug_input or title, "pagina")
        base, n = slug, 2
        while slug in site_content.RESERVED_SLUGS or (
            ctx.db.query(SitePage)
            .filter(SitePage.slug == slug, SitePage.id != (page.id if page else 0))
            .first()
        ):
            slug = f"{base[:140]}-{n}"
            n += 1

    is_new = page is None
    if page is None:
        page = SitePage(slug=slug, title=title)
        ctx.db.add(page)
    page.slug = slug
    page.title = title
    page.body_html = body_html
    page.meta_description = values["meta_description"] or None
    page.is_published = bool(values["is_published"])
    page.show_in_nav = bool(values["show_in_nav"])
    page.show_in_footer = bool(values["show_in_footer"])
    page.position = position
    ctx.db.flush()
    ctx.audit("crea" if is_new else "modifica", "pagina sito", page.id, title)
    site_content.invalidate(ctx.org.id)
    ctx.flash("Pagina pubblicata." if page.is_published else "Pagina salvata come bozza (non visibile sul sito).")
    if form.get("after") == "preview":
        return ctx.redirect(f"{PREFIX}/sito/pagine/{page.id}/anteprima")
    if system_slug:
        return ctx.redirect(f"{PREFIX}/sito/pagine/sistema/{system_slug}")
    return ctx.redirect(f"{PREFIX}/sito/pagine/{page.id}")
