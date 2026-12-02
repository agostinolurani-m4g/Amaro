"""Modelli del gestionale ASD: prima nota, adempimenti, comunicazioni, impostazioni.

Le tabelle sono create da ``Base.metadata.create_all`` all'avvio (main.on_startup):
basta che questo modulo sia importato prima. Nuove colonne su tabelle esistenti
vanno aggiunte in ``services.ensure_gestionale_schema``.
"""
from __future__ import annotations

from sqlalchemy import Boolean, Column, Date, DateTime, Integer, String, Text, func

from ..database import Base

ENTRY_KIND_IN = "entrata"
ENTRY_KIND_OUT = "uscita"

DEADLINE_STATUS_OPEN = "aperta"
DEADLINE_STATUS_DONE = "fatta"
DEADLINE_STATUS_CANCELLED = "annullata"  # soft delete: il seed standard non la ricrea


class LedgerEntry(Base):
    """Movimento di prima nota (rendiconto per cassa)."""

    __tablename__ = "gest_ledger_entries"

    id = Column(Integer, primary_key=True)
    date = Column(Date, nullable=False)
    kind = Column(String(10), nullable=False, default=ENTRY_KIND_IN)  # entrata | uscita
    amount_cents = Column(Integer, nullable=False, default=0)  # sempre positivo
    category = Column(String(60))  # chiave di LEDGER_CATEGORIES (vuoto = da categorizzare)
    description = Column(String(300), nullable=False, default="")
    counterparty = Column(String(160))
    method = Column(String(30))  # contanti | bonifico | carta | nexi | satispay | paypal | altro
    reference = Column(String(80))  # riferimento esterno (pagamento online, CRO…)
    source = Column(String(30), default="manuale")  # manuale | csv | online
    ai_suggested = Column(Boolean, default=False)
    notes = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Deadline(Base):
    """Adempimento / scadenza (fiscale, sportiva, organizzativa)."""

    __tablename__ = "gest_deadlines"

    id = Column(Integer, primary_key=True)
    title = Column(String(200), nullable=False)
    due_date = Column(Date, nullable=False)
    area = Column(String(40), default="organizzazione")  # fiscale | sportiva | assemblea | organizzazione
    description = Column(Text)
    status = Column(String(20), default=DEADLINE_STATUS_OPEN)
    template_key = Column(String(60))  # per non duplicare gli adempimenti standard
    completed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Communication(Base):
    """Bozza o comunicazione inviata (verbali, newsletter, post social…)."""

    __tablename__ = "gest_communications"

    id = Column(Integer, primary_key=True)
    kind = Column(String(40), nullable=False)  # chiave di WRITING_KINDS
    title = Column(String(200), nullable=False)
    brief = Column(Text)
    body = Column(Text, nullable=False, default="")
    ai_generated = Column(Boolean, default=False)
    audience = Column(String(40))  # segmento destinatari se inviata
    sent_at = Column(DateTime(timezone=True))
    sent_count = Column(Integer)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class OrgSetting(Base):
    """Impostazioni dell'associazione (chiave/valore): rende il gestionale riusabile da qualsiasi ASD."""

    __tablename__ = "gest_org_settings"

    key = Column(String(60), primary_key=True)
    value = Column(Text)
