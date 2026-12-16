"""Sito pubblico modificabile dal gestionale: testi/impostazioni e pagine libere."""
from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped

from ..database import Base, TenantMixin


class SiteSetting(TenantMixin, Base):
    """Un testo o un'opzione del sito (chiavi e valori predefiniti in `app/site_content.py`)."""

    __tablename__ = "site_settings"
    __table_args__ = (UniqueConstraint("organization_id", "key", name="uq_site_setting_key"),)

    id: Mapped[int] = Column(Integer, primary_key=True)
    key: Mapped[str] = Column(String(80), nullable=False)
    value: Mapped[str | None] = Column(Text)
    updated_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class SitePage(TenantMixin, Base):
    """Pagina del sito scritta dallo staff (`/pagine/<slug>`), più le pagine di sistema
    come "associazione" (`/associazione`)."""

    __tablename__ = "site_pages"
    __table_args__ = (UniqueConstraint("organization_id", "slug", name="uq_site_page_slug"),)

    id: Mapped[int] = Column(Integer, primary_key=True)
    slug: Mapped[str] = Column(String(150), nullable=False)
    title: Mapped[str] = Column(String(200), nullable=False)
    body_html: Mapped[str | None] = Column(Text)
    meta_description: Mapped[str | None] = Column(String(300))
    is_published: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    show_in_nav: Mapped[bool] = Column(Boolean, nullable=False, default=False)
    show_in_footer: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    position: Mapped[int] = Column(Integer, nullable=False, default=0)
    created_at: Mapped[DateTime] = Column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
