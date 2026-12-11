"""Contenuti del sito nel gestionale: Foto, Blog, Merch.

Sostituisce le viste sqladmin PhotoAdminView, BlogAdminView e MerchItemAdmin.
Tutte le rotte richiedono il permesso `contenuti.edit` e la funzione "sito" attiva.
"""
from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from .. import content
from ..models import BlogPost, MerchItem, Photo, PhotoAlbum
from .core import (
    PREFIX,
    Ctx,
    form_flag,
    form_text,
    get_ctx,
    not_found,
    parse_date,
    parse_euro,
    parse_int,
    slugify,
    unique_slug,
)

router = APIRouter(prefix=PREFIX, include_in_schema=False)

MAX_UPLOAD_FILES = 200


def _guard(ctx: Ctx) -> None:
    ctx.require("contenuti.edit")
    ctx.require_feature("sito")


def _uploaded_files(form, name: str) -> list[UploadFile]:  # type: ignore[no-untyped-def]
    return [
        item
        for item in form.getlist(name)
        if isinstance(item, UploadFile) and item.filename
    ]


async def _save_uploads_as_photos(
    ctx: Ctx,
    uploads: list[UploadFile],
    *,
    album_id: int | None = None,
    show_on_home: bool = False,
    source: str = "gallery",
) -> tuple[list[Photo], list[str]]:
    saved: list[Photo] = []
    errors: list[str] = []
    for upload in uploads:
        data = await upload.read()
        await upload.close()
        try:
            photo = await run_in_threadpool(
                content.create_photo, ctx.db, data, upload.filename, album_id, show_on_home, source
            )
        except content.PhotoError as exc:
            errors.append(str(exc))
            continue
        saved.append(photo)
    return saved, errors


# ===========================================================================
# FOTO
# ===========================================================================


def _album_by_id(ctx: Ctx, raw: object) -> PhotoAlbum | None:
    text = str(raw or "").strip()
    return ctx.db.get(PhotoAlbum, int(text)) if text.isdigit() else None


@router.get("/foto")
def foto_list(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    albums = (
        ctx.db.query(PhotoAlbum)
        .order_by(PhotoAlbum.date.is_(None), PhotoAlbum.date.desc(), PhotoAlbum.id.desc())
        .all()
    )
    rows = [
        {"album": a, "count": len(a.photos), "cover": content.album_cover(ctx.db, a)}
        for a in albums
    ]
    selected = _album_by_id(ctx, ctx.request.query_params.get("album"))
    if ctx.request.query_params.get("album") and selected is None:
        raise not_found("Album")
    loose: list[Photo] = []
    if selected is None:
        loose = (
            ctx.db.query(Photo)
            .filter(Photo.album_id.is_(None), Photo.source == "gallery")
            .order_by(Photo.created_at.desc(), Photo.id.desc())
            .all()
        )
    return ctx.render(
        "foto_list.html",
        active="foto",
        albums=rows,
        selected=selected,
        selected_photos=list(selected.photos) if selected else [],
        loose_photos=loose,
    )


@router.post("/foto")
async def foto_post(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    form = await ctx.form(max_files=MAX_UPLOAD_FILES)
    action = form.get("action")
    redirect_album: int | None = None

    if action == "upload":
        choice = str(form.get("album_choice") or "")
        album: PhotoAlbum | None = None
        errors: list[str] = []
        new_album = False
        if choice == "new":
            title = (form_text(form, "new_album_title", 160) or "")
            if not title:
                errors.append("Scrivi il nome del nuovo album.")
            else:
                try:
                    album_date = parse_date(form.get("new_album_date"))
                except ValueError:
                    album_date = None
                album = PhotoAlbum(
                    title=title,
                    slug=unique_slug(ctx.db, PhotoAlbum, slugify(title, "album")),
                    date=album_date,
                    is_published=True,
                )
                ctx.db.add(album)
                ctx.db.flush()
                new_album = True
        elif choice.isdigit():
            album = ctx.db.get(PhotoAlbum, int(choice))
            if album is None:
                errors.append("Album non trovato.")
        uploads = _uploaded_files(form, "files")
        if not errors and not uploads:
            errors.append("Scegli almeno una foto.")
        if errors:
            ctx.db.rollback()
            for message in errors:
                ctx.flash(message, "bad")
            return ctx.redirect(f"{PREFIX}/foto")
        saved, upload_errors = await _save_uploads_as_photos(
            ctx,
            uploads,
            album_id=album.id if album else None,
            show_on_home=form_flag(form, "show_on_home"),
        )
        if new_album and album is not None and not saved:
            ctx.db.delete(album)  # niente album vuoti creati per un caricamento fallito
            album = None
        ctx.db.commit()
        if saved:
            where = f"nell'album «{album.title}»" if album else "senza album"
            ctx.flash(f"Caricate {len(saved)} foto {where}.")
            ctx.audit("carica", "foto", album.id if album else None, f"{len(saved)} foto")
        for message in upload_errors:
            ctx.flash(message, "bad")
        redirect_album = album.id if album else None

    elif action in {"save_album", "save_loose"}:
        album = None
        if action == "save_album":
            album = _album_by_id(ctx, form.get("album_id"))
            if album is None:
                raise not_found("Album")
            title = form_text(form, "title", 160)
            if title:
                album.title = title
            album.description = form_text(form, "description", 4000)
            try:
                album.date = parse_date(form.get("date"))
            except ValueError:
                ctx.flash("Data dell'album non valida: lasciata invariata.", "warn")
            album.is_published = form_flag(form, "is_published")
            photos = list(album.photos)
        else:
            photos = (
                ctx.db.query(Photo)
                .filter(Photo.album_id.is_(None), Photo.source == "gallery")
                .all()
            )
        deleted = 0
        for photo in photos:
            if form_flag(form, f"delete_{photo.id}"):
                content.delete_photo(ctx.db, photo)
                deleted += 1
                continue
            photo.caption = form_text(form, f"caption_{photo.id}", 240)
            photo.show_on_home = form_flag(form, f"home_{photo.id}")
        if album is not None:
            cover_raw = str(form.get("cover_photo_id") or "")
            album.cover_photo_id = int(cover_raw) if cover_raw.isdigit() else None
        ctx.db.commit()
        message = "Modifiche salvate."
        if deleted:
            message += f" Eliminate {deleted} foto."
        ctx.flash(message)
        ctx.audit("modifica", "album" if album else "foto", album.id if album else None, message)
        redirect_album = album.id if album else None

    elif action == "delete_album":
        album = _album_by_id(ctx, form.get("album_id"))
        if album is None:
            raise not_found("Album")
        title, album_id = album.title, album.id
        for photo in list(album.photos):
            content.delete_photo(ctx.db, photo)
        ctx.db.delete(album)
        ctx.db.commit()
        ctx.flash(f"Album «{title}» eliminato con tutte le sue foto.")
        ctx.audit("elimina", "album", album_id, title)
    else:
        ctx.flash("Azione non valida.", "bad")

    url = f"{PREFIX}/foto"
    if redirect_album:
        url += f"?album={redirect_album}"
    return ctx.redirect(url)


@router.post("/foto/{photo_id:int}/sposta")
async def foto_move(photo_id: int, ctx: Ctx = Depends(get_ctx)):
    """Sposta la foto di una posizione (su/giù) nel suo album."""
    _guard(ctx)
    form = await ctx.form()
    photo = ctx.db.get(Photo, photo_id)
    if photo is None or photo.source != "gallery":
        raise not_found("Foto")
    direction = str(form.get("dir") or "")
    siblings = list(
        ctx.db.query(Photo)
        .filter(Photo.album_id == photo.album_id if photo.album_id else Photo.album_id.is_(None))
        .filter(Photo.source == "gallery")
        .order_by(Photo.position, Photo.id)
        .all()
    )
    index = next((i for i, p in enumerate(siblings) if p.id == photo.id), None)
    if index is not None and direction in {"su", "giu"}:
        target = index - 1 if direction == "su" else index + 1
        if 0 <= target < len(siblings):
            siblings[index], siblings[target] = siblings[target], siblings[index]
        for position, item in enumerate(siblings, start=1):
            item.position = position
        ctx.db.commit()
    url = f"{PREFIX}/foto"
    if photo.album_id:
        url += f"?album={photo.album_id}"
    return ctx.redirect(url)


# ===========================================================================
# BLOG
# ===========================================================================


def _post_or_404(ctx: Ctx, post_id: int) -> BlogPost:
    post = ctx.db.get(BlogPost, post_id)
    if post is None:
        raise not_found("Articolo")
    return post


def _blog_form_values(post: BlogPost | None, overrides: dict[str, object] | None = None) -> dict:
    published_date = ""
    if post and post.published_at:
        published_date = post.published_at.date().isoformat()
    values = {
        "title": post.title if post else "",
        "slug": post.slug if post else "",
        "excerpt": (post.excerpt if post else "") or "",
        "body_html": content.sanitize_blog_html(post.body_html) if post else "",
        "is_published": bool(post and post.is_published),
        "published_date": published_date,
    }
    values.update(overrides or {})
    return values


def _render_blog_form(
    ctx: Ctx, post: BlogPost | None, overrides: dict | None = None, error: str | None = None
):  # type: ignore[no-untyped-def]
    return ctx.render(
        "blog_edit.html",
        status_code=400 if error else 200,
        active="blog",
        post=post,
        form=_blog_form_values(post, overrides),
        error=error,
    )


@router.get("/blog")
def blog_list(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    posts = (
        ctx.db.query(BlogPost)
        .order_by(BlogPost.is_published.asc(), BlogPost.published_at.desc(), BlogPost.id.desc())
        .all()
    )
    return ctx.render("blog_list.html", active="blog", posts=posts)


@router.get("/blog/nuovo")
def blog_new(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    return _render_blog_form(ctx, None)


@router.post("/blog/nuovo")
async def blog_create(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    form = await ctx.form(max_files=1)
    return await _blog_save(ctx, form, None)


@router.post("/blog/immagine")
async def blog_image(ctx: Ctx = Depends(get_ctx)):
    """Upload dal pulsante immagine dell'editor: risponde con l'URL da inserire."""
    _guard(ctx)
    form = await ctx.form(max_files=1)
    uploads = _uploaded_files(form, "file")
    if not uploads:
        return JSONResponse({"error": "Nessuna foto ricevuta."}, status_code=400)
    saved, errors = await _save_uploads_as_photos(ctx, uploads[:1], source="blog")
    if not saved:
        ctx.db.rollback()
        return JSONResponse(
            {"error": errors[0] if errors else "Caricamento non riuscito."}, status_code=400
        )
    ctx.db.commit()
    return JSONResponse({"url": saved[0].url})


@router.get("/blog/{post_id:int}")
def blog_edit(post_id: int, ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    return _render_blog_form(ctx, _post_or_404(ctx, post_id))


@router.post("/blog/{post_id:int}")
async def blog_update(post_id: int, ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    post = _post_or_404(ctx, post_id)
    form = await ctx.form(max_files=1)
    return await _blog_save(ctx, form, post)


@router.get("/blog/{post_id:int}/anteprima")
def blog_preview(post_id: int, ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    return content.render_blog_post(ctx.request, _post_or_404(ctx, post_id), preview=True)


@router.post("/blog/{post_id:int}/elimina")
async def blog_delete(post_id: int, ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    await ctx.form()
    post = _post_or_404(ctx, post_id)
    title = post.title
    content.delete_blog_post(ctx.db, post)
    ctx.db.commit()
    ctx.flash(f"Articolo «{title}» eliminato.")
    ctx.audit("elimina", "articolo", post_id, title)
    return ctx.redirect(f"{PREFIX}/blog")


async def _blog_save(ctx: Ctx, form, post: BlogPost | None):  # type: ignore[no-untyped-def]
    title = (form_text(form, "title", 200) or "")
    slug_input = str(form.get("slug") or "").strip()
    body_html = content.sanitize_blog_html(str(form.get("body_html") or ""))
    values = {
        "title": title,
        "slug": slug_input,
        "excerpt": str(form.get("excerpt") or "").strip()[:400],
        "body_html": body_html,
        "is_published": form_flag(form, "is_published"),
        "published_date": str(form.get("published_date") or "").strip(),
    }
    if not title:
        return _render_blog_form(ctx, post, values, "Il titolo è obbligatorio.")
    if values["is_published"] and not content.html_to_text(body_html) and "<img" not in body_html:
        return _render_blog_form(ctx, post, values, "Non puoi pubblicare un articolo vuoto.")
    try:
        chosen_date = parse_date(values["published_date"])
    except ValueError:
        return _render_blog_form(ctx, post, values, "La data dell'articolo non è valida.")

    new_cover: Photo | None = None
    cover_uploads = _uploaded_files(form, "cover")
    if cover_uploads:
        saved, errors = await _save_uploads_as_photos(ctx, cover_uploads[:1], source="blog")
        if not saved:
            ctx.db.rollback()
            return _render_blog_form(ctx, post, values, errors[0])
        new_cover = saved[0]

    is_new = post is None
    if post is None:
        post = BlogPost()
        ctx.db.add(post)
    post.slug = unique_slug(ctx.db, BlogPost, slugify(slug_input or title, "articolo"), post.id)
    post.title = title
    post.excerpt = values["excerpt"] or None
    post.body_html = body_html

    old_cover = post.cover_photo
    if new_cover is not None:
        post.cover_photo = new_cover
    elif form_flag(form, "remove_cover"):
        post.cover_photo = None
    if old_cover is not None and old_cover is not post.cover_photo and old_cover.source == "blog":
        ctx.db.flush()
        content.delete_photo(ctx.db, old_cover)

    post.is_published = bool(values["is_published"])
    if chosen_date:
        current = post.published_at.date() if post.published_at else None
        if current != chosen_date:
            post.published_at = datetime(chosen_date.year, chosen_date.month, chosen_date.day, 12, 0)
    elif post.is_published and not post.published_at:
        post.published_at = content.utcnow()
    ctx.db.commit()

    state = "pubblicato" if post.is_published else "salvato come bozza"
    ctx.flash(f"Articolo {'creato e ' if is_new else ''}{state}.")
    ctx.audit("crea" if is_new else "modifica", "articolo", post.id, post.title)
    if form.get("after") == "preview":
        return ctx.redirect(f"{PREFIX}/blog/{post.id}/anteprima")
    return ctx.redirect(f"{PREFIX}/blog/{post.id}")


# ===========================================================================
# MERCH
# ===========================================================================


def _merch_or_404(ctx: Ctx, item_id: int) -> MerchItem:
    item = ctx.db.get(MerchItem, item_id)
    if item is None:
        raise not_found("Articolo merch")
    return item


@router.get("/merch")
def merch_list(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    items = ctx.db.query(MerchItem).order_by(MerchItem.name).all()
    return ctx.render("merch_list.html", active="merch", items=items)


@router.get("/merch/nuovo")
def merch_new(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    return ctx.render("merch_edit.html", active="merch", item=None, form={}, error=None)


@router.post("/merch/nuovo")
async def merch_create(ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    form = await ctx.form(max_files=1)
    return await _merch_save(ctx, form, None)


@router.get("/merch/{item_id:int}")
def merch_edit(item_id: int, ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    return ctx.render(
        "merch_edit.html", active="merch", item=_merch_or_404(ctx, item_id), form={}, error=None
    )


@router.post("/merch/{item_id:int}")
async def merch_update(item_id: int, ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    item = _merch_or_404(ctx, item_id)
    form = await ctx.form(max_files=1)
    return await _merch_save(ctx, form, item)


@router.post("/merch/{item_id:int}/elimina")
async def merch_delete(item_id: int, ctx: Ctx = Depends(get_ctx)):
    _guard(ctx)
    await ctx.form()
    item = _merch_or_404(ctx, item_id)
    name = item.name
    ctx.db.delete(item)
    ctx.db.commit()
    ctx.flash(f"«{name}» eliminato dal merch.")
    ctx.audit("elimina", "merch", item_id, name)
    return ctx.redirect(f"{PREFIX}/merch")


async def _merch_save(ctx: Ctx, form, item: MerchItem | None):  # type: ignore[no-untyped-def]
    values = {
        "name": form_text(form, "name", 140) or "",
        "slug": str(form.get("slug") or "").strip(),
        "description": str(form.get("description") or "").strip(),
        "price": str(form.get("price") or "").strip(),
        "stock": str(form.get("stock") or "").strip(),
        "image_url": str(form.get("image_url") or "").strip()[:255],
    }

    def fail(message: str):  # type: ignore[no-untyped-def]
        return ctx.render(
            "merch_edit.html",
            status_code=400,
            active="merch",
            item=item,
            form=values,
            error=message,
        )

    if not values["name"]:
        return fail("Il nome è obbligatorio.")
    try:
        price_cents = parse_euro(values["price"]) or 0
        stock = parse_int(values["stock"], minimum=0, maximum=1_000_000) or 0
    except ValueError as exc:
        return fail(str(exc))
    image_url = values["image_url"]
    # ammessi: link http(s), percorsi assoluti (/media/...) e file del sito in /static (img/...)
    if image_url and not (
        image_url.startswith(("http://", "https://", "/"))
        or re.fullmatch(r"[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-][A-Za-z0-9_.\-]*)*", image_url)
    ):
        return fail("L'indirizzo dell'immagine deve iniziare con http://, https://, / oppure essere un file del sito (img/...).")

    uploads = _uploaded_files(form, "image")
    if uploads:
        saved, errors = await _save_uploads_as_photos(ctx, uploads[:1], source="merch")
        if not saved:
            ctx.db.rollback()
            return fail(errors[0])
        image_url = saved[0].url

    is_new = item is None
    if item is None:
        item = MerchItem()
        ctx.db.add(item)
    item.slug = unique_slug(
        ctx.db, MerchItem, slugify(values["slug"] or values["name"], "articolo"), item.id
    )
    item.name = values["name"]
    item.description = values["description"] or None
    item.price_cents = price_cents
    item.stock = stock
    item.image_url = image_url or None
    ctx.db.commit()
    ctx.flash("Articolo creato." if is_new else "Articolo salvato.")
    ctx.audit("crea" if is_new else "modifica", "merch", item.id, item.name)
    return ctx.redirect(f"{PREFIX}/merch")
